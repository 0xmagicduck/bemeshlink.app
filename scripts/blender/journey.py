"""The film "The journey of a message" (Join view): one take over a Belgian landscape at night, from the phone that sends
to the phone that receives, following the message from antenna to antenna. Run by render.py, or by hand:

    blender --background --factory-startup --python scripts/blender/journey.py -- --assets <folder> --out <folder> --frames 0,72

The loop has no seam because the world repeats: it is one tile STEP long, laid several times along +y, and in LOOP seconds
the camera moves by exactly one tile. The phone that receives stands where the phone that sends stood, one tile further,
and answers in turn. Everything that moves is a function of the tile's own time (t - k * LOOP for the tile k).

The town, the phones, the radios, the repeaters, the wave and the clouds overhead are modelled here. The scans (moss, firs, rocks,
brick, cobbles, the evening sky behind the clouds) come from Poly Haven, CC0, fetched by render.py. One unit is about 10 cm of the model."""
import argparse
import math
import random
import re
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

FPS, LOOP, STEP = 24, 12.0, 30.0
YELLOW = (0.982, 0.703, 0.018)          # #fdda24, linear
ZINC = (0.766, 0.799, 0.815)            # #e3e7e9, linear
CUTS = {"wide": (1920, 1080, 31.0), "tall": (1080, 1350, 47.0)}
R1, R2 = Vector((0.98, 8.6, 0.0)), Vector((0.55, 20.6, 0.0))      # the roof, the hill (z is found below)
PHONE, RADIO = Vector((-0.42, 0.0, 0.0)), Vector((0.52, 0.12, 0.0))
SEND, ROOF, ROOF_OUT, HILL, HILL_OUT, ARRIVE = 0.95, 2.75, 3.75, 6.0, 7.1, 9.35    # seconds of the tile's time


# ---------------------------------------------------------------- land
def fields(seed=7, nx=256, ny=240):
    """A rough surface that repeats every STEP along y (and every 32 across), as a function."""
    rng = np.random.default_rng(seed)
    fx, fy = np.fft.fftfreq(nx, 32 / nx), np.fft.fftfreq(ny, STEP / ny)
    f = np.hypot(*np.meshgrid(fx, fy))
    f[0, 0] = 1
    spectrum = np.fft.fft2(rng.normal(size=(ny, nx))) * f ** -1.7 * (f > 0.09)
    z = np.fft.ifft2(spectrum).real
    z /= z.std()

    def at(x, y):
        u, v = (np.asarray(x, float) / 32 * nx) % nx, (np.asarray(y, float) / STEP * ny) % ny
        i, j = u.astype(int), v.astype(int)
        a, b = u - i, v - j
        a, b = a * a * (3 - 2 * a), b * b * (3 - 2 * b)
        i, j = i % nx, j % ny
        i2, j2 = (i + 1) % nx, (j + 1) % ny
        return (z[j, i] * (1 - a) + z[j, i2] * a) * (1 - b) + (z[j2, i] * (1 - a) + z[j2, i2] * a) * b
    return at


ROUGH = fields()


def ease(a, b, x):
    t = np.clip((np.asarray(x, float) - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def height(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    w = (y + 6) % STEP - 6                                  # the tile runs from -6 to 24, the phone at 0
    town = ease(2.1, 3.0, w) * (1 - ease(13.4, 15.2, w)) * (1 - ease(6.3, 8.2, np.abs(x)))
    knoll = np.exp(-(np.maximum(0, np.hypot(x * 0.8, w) - 1.0) / 0.9) ** 2)
    d = w - R2.y
    hill = 3.5 * np.exp(-((x - R2.x) / 3.2) ** 2 / 2 - (d / 2.45) ** 2 / 2)
    sides = 2.6 * ease(4.5, 11.5, np.abs(x + 0.4)) * (0.85 + 0.25 * np.sin(2 * np.pi * w / STEP * 2 + np.sign(x)))
    z = hill + sides + 0.42 * knoll + 0.16 * ROUGH(x, y) * (1 - 0.8 * knoll) * (0.5 + 0.5 * ease(0, 3, hill + sides))
    return z * (1 - town)


def ground(x, y):
    return float(height(x, y))


# ---------------------------------------------------------------- camera
#  time, position, looked at, sharp at
SHOTS = [(0.0, (0.40, -3.0, 1.30), (0.08, 0.4, 1.20), (-0.3, 0.0, 1.1)),
         (0.8, (0.62, -2.55, 1.32), (0.16, 0.6, 1.30), (0.35, 0.02, 1.2)),
         (1.45, (0.98, -1.35, 1.46), (0.42, 2.2, 1.56), (0.6, 0.2, 1.5)),
         (2.1, (1.02, 0.9, 1.78), (0.80, 6.0, 1.95), (0.98, 8.0, 1.8)),
         (2.85, (0.36, 3.9, 1.80), (0.86, 8.6, 1.96), (0.98, 8.5, 1.85)),
         (3.6, (-0.22, 6.2, 1.86), (0.95, 8.75, 1.98), (0.98, 8.5, 1.85)),
         (4.5, (-0.34, 8.0, 2.18), (0.90, 9.6, 2.22), (0.98, 8.6, 1.9)),
         (5.4, (-0.62, 11.8, 2.95), (0.45, 18.0, 4.05), (0.5, 17.0, 3.6)),
         (6.2, (-0.72, 16.4, 3.86), (0.62, 20.7, 4.55), (0.55, 20.5, 4.35)),
         (7.1, (-0.62, 18.9, 4.30), (0.72, 20.9, 4.46), (0.55, 20.5, 4.35)),
         (8.2, (-0.36, 21.9, 4.35), (0.25, 27.0, 2.75), (0.3, 26.0, 2.4)),
         (9.4, (0.10, 24.5, 2.85), (0.12, 30.0, 1.55), (0.1, 30.0, 1.2)),
         (10.6, (0.24, 26.2, 1.72), (0.06, 30.2, 1.22), (-0.3, 30.0, 1.1))]


def periodic(times, values):
    """A smooth curve through the values, back to the first after LOOP (cubic, C2)."""
    t, v = np.array(times), np.array(values, float)
    n = len(t)
    h = np.diff(np.append(t, t[0] + LOOP))
    a, r = np.zeros((n, n)), np.zeros_like(v)
    for i in range(n):
        p, q = (i - 1) % n, (i + 1) % n
        a[i, p] += h[p]
        a[i, i] += 2 * (h[p] + h[i])
        a[i, q] += h[i]
        r[i] = 6 * ((v[q] - v[i]) / h[i] - (v[i] - v[p]) / h[p])
    m = np.linalg.solve(a, r)

    def at(x):
        x = x % LOOP
        i = int(np.searchsorted(t, x, "right")) - 1
        q, s = (i + 1) % n, x - t[i]
        e = h[i] - s
        return (m[i] * e ** 3 + m[q] * s ** 3) / (6 * h[i]) + (v[i] / h[i] - m[i] * h[i] / 6) * e + (v[q] / h[i] - m[q] * h[i] / 6) * s
    return at


def path():
    times = [s[0] for s in SHOTS]
    drift = lambda t: np.array([0, STEP * t / LOOP, 0])
    curves = [periodic(times, [np.array(s[k]) - drift(s[0]) for s in SHOTS]) for k in (1, 2, 3)]
    return lambda t: [c(t) + drift(t) for c in curves]


CAMERA = path()


def hand(t, seed):
    """The breath of someone holding the camera: slow, never twice the same, and back to its start after LOOP."""
    rng = random.Random(seed)
    waves = [(k, rng.uniform(0, 6.3), 1.6 / k ** 0.8) for k in (3, 5, 7, 11, 17, 23) for _ in range(3)]
    return Vector([sum(a * math.sin(2 * math.pi * k * t / LOOP + p) for k, p, a in waves[i::3]) for i in range(3)])


# ---------------------------------------------------------------- meshes
def new_object(name, mesh, collection, materials=(), at=None):
    ob = bpy.data.objects.new(name, mesh)
    for m in materials:
        mesh.materials.append(m)
    if at is not None:
        ob.matrix_world = at
    collection.objects.link(ob)
    return ob


class Kit:
    """Parts of one object, gathered in a mesh; `bevel` rounds every hard edge."""

    def __init__(self):
        self.bm = bmesh.new()
        self.uv = self.bm.loops.layers.uv.new("UVMap")

    def _tag(self, faces, mat, smooth=False):
        for f in faces:
            f.material_index, f.smooth = mat, smooth
        return faces

    def box(self, c, s, mat=0, turn=None):
        r = bmesh.ops.create_cube(self.bm, size=1)
        m = Matrix.Translation(c) @ (turn.to_4x4() if turn else Matrix()) @ Matrix.Diagonal((*s, 1))
        bmesh.ops.transform(self.bm, matrix=m, verts=r["verts"])
        self._tag({f for v in r["verts"] for f in v.link_faces}, mat)
        return self

    def poly(self, points, mat=0):
        self._tag([self.bm.faces.new([self.bm.verts.new(p) for p in points])], mat)
        return self

    def slab(self, w, h, d, r, mat=0, at=Matrix(), n=8, face=None):
        """A rounded rectangle w x h, d thick (towards +y), its front at y = 0; `face`: the material of the front, mapped 0..1."""
        ring = []
        for cx, cz, a0 in ((w / 2 - r, h / 2 - r, 0), (-w / 2 + r, h / 2 - r, 90), (-w / 2 + r, -h / 2 + r, 180), (w / 2 - r, -h / 2 + r, 270)):
            for k in range(n + 1):
                a = math.radians(a0 + 90 * k / n)
                ring.append((cx + r * math.cos(a), cz + r * math.sin(a)))
        front = [self.bm.verts.new(at @ Vector((x, 0, z))) for x, z in ring]
        back = [self.bm.verts.new(at @ Vector((x, d, z))) for x, z in ring]
        f = self.bm.faces.new(front)
        f.material_index = mat if face is None else face
        for loop, (x, z) in zip(f.loops, ring):
            loop[self.uv].uv = (x / w + 0.5, z / h + 0.5)
        self._tag([self.bm.faces.new(back[::-1])], mat)
        m = len(ring)
        self._tag([self.bm.faces.new((front[(i + 1) % m], front[i], back[i], back[(i + 1) % m])) for i in range(m)], mat, True)
        return self

    def lathe(self, base, axis, profile, mat=0, seg=20, smooth=True):
        """Rings (distance along the axis, radius) turned around it."""
        z = Vector(axis).normalized()
        x = z.orthogonal().normalized()
        y = z.cross(x)
        rows = [[self.bm.verts.new(Vector(base) + z * d + (x * math.cos(a) + y * math.sin(a)) * max(r, 1e-5))
                 for a in (2 * math.pi * k / seg for k in range(seg))] for d, r in profile]
        faces = [self.bm.faces.new((p[k], p[(k + 1) % seg], q[(k + 1) % seg], q[k])) for p, q in zip(rows, rows[1:]) for k in range(seg)]
        faces += [self.bm.faces.new(rows[0][::-1]), self.bm.faces.new(rows[-1])]
        self._tag(faces, mat, smooth)
        return self

    def rod(self, a, b, r, mat=0, seg=16):
        a, b = Vector(a), Vector(b)
        n = (b - a).length
        c = min(r * 0.25, n * 0.2)
        return self.lathe(a, b - a, [(0, r - c), (c, r), (n - c, r), (n, r - c)], mat, seg)

    def tube(self, points, r, mat=0, seg=10):
        pts = [Vector(p) for p in points]
        rows, x = [], None
        for i, p in enumerate(pts):
            t = (pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]).normalized()
            x = (t.orthogonal() if x is None else x - t * x.dot(t)).normalized()
            y = t.cross(x)
            rows.append([self.bm.verts.new(p + (x * math.cos(a) + y * math.sin(a)) * r) for a in (2 * math.pi * k / seg for k in range(seg))])
        self._tag([self.bm.faces.new((p[k], p[(k + 1) % seg], q[(k + 1) % seg], q[k])) for p, q in zip(rows, rows[1:]) for k in range(seg)], mat, True)
        return self

    def done(self, name, collection, materials, bevel=0.0, at=None, segments=2):
        bmesh.ops.recalc_face_normals(self.bm, faces=self.bm.faces)
        mesh = bpy.data.meshes.new(name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        ob = new_object(name, mesh, collection, materials, at)
        if bevel:
            b = ob.modifiers.new("bevel", "BEVEL")
            b.width, b.segments, b.limit_method, b.angle_limit, b.harden_normals = bevel, segments, "ANGLE", math.radians(50), True
        return ob


def curve(points, n=24):
    """A smooth line through a few points (Catmull-Rom)."""
    p = [Vector(q) for q in points]
    p = [2 * p[0] - p[1], *p, 2 * p[-1] - p[-2]]
    out = []
    for i in range(1, len(p) - 2):
        for k in range(n):
            t = k / n
            out.append(0.5 * (2 * p[i] + (p[i + 1] - p[i - 1]) * t + (2 * p[i - 1] - 5 * p[i] + 4 * p[i + 1] - p[i + 2]) * t ** 2
                              + (3 * p[i] - p[i - 1] - 3 * p[i + 1] + p[i + 2]) * t ** 3))
    return [*out, p[-2]]


def grid_mesh(name, v, f, collection, materials, smooth=True, attribute=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([], [], [])
    mesh.vertices.add(len(v))
    mesh.vertices.foreach_set("co", np.asarray(v, np.float32).ravel())
    f = np.asarray(f, np.int32)
    mesh.loops.add(f.size)
    mesh.loops.foreach_set("vertex_index", f.ravel())
    mesh.polygons.add(len(f))
    mesh.polygons.foreach_set("loop_start", np.arange(0, f.size, f.shape[1], dtype=np.int32))
    mesh.polygons.foreach_set("use_smooth", np.full(len(f), smooth))
    mesh.update(calc_edges=True)
    for key, values in (attribute or {}).items():
        mesh.attributes.new(key, "FLOAT", "POINT").data.foreach_set("value", np.asarray(values, np.float32))
    return new_object(name, mesh, collection, materials)


# ---------------------------------------------------------------- materials
class Nodes:
    """A material's node tree, written as expressions."""

    def __init__(self, name):
        self.material = bpy.data.materials.new(name)
        self.material.use_nodes = True
        self.tree = self.material.node_tree
        self.out = self.tree.nodes["Material Output"]
        self.bsdf = self.tree.nodes["Principled BSDF"]

    def add(self, kind, inputs=None, out=0, **settings):
        node = self.tree.nodes.new(kind)
        for key, value in settings.items():
            setattr(node, key, value)
        for key, value in (inputs or {}).items():
            self.put(node.inputs[key], value)
        return node.outputs[out]

    def put(self, socket, value):
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        elif isinstance(value, tuple) and len(value) == 3 and socket.type == "RGBA":
            socket.default_value = (*value, 1)
        else:
            socket.default_value = value

    def set(self, **inputs):
        for key, value in inputs.items():
            self.put(self.bsdf.inputs[key.replace("_", " ")], value)
        return self

    def math(self, op, a, b=0.0, c=0.0, clamp=False):
        return self.add("ShaderNodeMath", {0: a, 1: b, 2: c}, operation=op, use_clamp=clamp)

    def ramp(self, value, a, b, to=(0.0, 1.0)):
        return self.add("ShaderNodeMapRange", {"Value": value, "From Min": a, "From Max": b, "To Min": to[0], "To Max": to[1]}, interpolation_type="SMOOTHSTEP")

    def mix(self, k, a, b, blend="MIX"):
        node = self.tree.nodes.new("ShaderNodeMix")
        node.data_type, node.blend_type = "RGBA", blend
        for i, value in ((0, k), (6, a), (7, b)):
            self.put(node.inputs[i], value)
        return node.outputs[2]

    def noise(self, scale, detail=6.0, rough=0.6, where=None):
        inputs = {"Scale": scale, "Detail": detail, "Roughness": rough}
        if where is not None:
            inputs["Vector"] = where
        return self.add("ShaderNodeTexNoise", inputs)

    def coords(self, kind="Object"):
        return self.add("ShaderNodeTexCoord", out=("Generated", "Normal", "UV", "Object").index(kind))

    def bump(self, h, strength, distance):
        return self.add("ShaderNodeBump", {"Height": h, "Strength": strength, "Distance": distance})

    def random(self):
        return self.add("ShaderNodeObjectInfo", out=5)


def scan(name, asset, scale, depth, tint=(1, 1, 1), gain=1.0, wet=0.0, vary=0.0, grey=1.0):
    """A scanned surface laid from the three sides, `scale` repeats per unit; wet: how much rain it keeps (a dark, glossy film)."""
    n = Nodes(name)
    where = n.add("ShaderNodeMapping", {"Vector": n.coords(), "Scale": (scale,) * 3})

    def picture(part, data=True):
        file = ASSETS / "textures" / asset / f"{part}.jpg"
        im = bpy.data.images.load(str(file), check_existing=True)
        im.colorspace_settings.name = "Non-Color" if data else "sRGB"
        return n.add("ShaderNodeTexImage", {"Vector": where}, image=im, projection="BOX", projection_blend=0.25)
    colour = n.mix(1.0, picture("diff", False), tuple(gain * t for t in tint), "MULTIPLY")
    if grey < 1:
        colour = n.add("ShaderNodeHueSaturation", {"Color": colour, "Saturation": grey})
    rough = n.add("ShaderNodeSeparateColor", {0: picture("rough")})
    relief = n.add("ShaderNodeSeparateColor", {0: picture("disp")})
    if vary:
        colour = n.add("ShaderNodeHueSaturation", {"Color": colour, "Value": n.math("MULTIPLY_ADD", n.random(), 2 * vary, 1 - vary), "Saturation": n.math("MULTIPLY_ADD", n.random(), 0.5, 0.6)})
    # streaks and stains, so that no two walls are alike
    stain = n.ramp(n.noise(1.7, 8, 0.65), 0.35, 0.7)
    colour = n.mix(0.55, colour, n.mix(stain, (0.42, 0.42, 0.42), (1, 1, 1)), "MULTIPLY")
    if wet:
        film = n.math("MULTIPLY", n.ramp(n.noise(0.9, 5, 0.55), 0.38, 0.62), wet)
        colour = n.mix(n.math("MULTIPLY", film, 0.55), colour, (0.0, 0.0, 0.0))
        rough = n.math("ADD", n.math("MULTIPLY", rough, n.math("SUBTRACT", 1.0, film)), n.math("MULTIPLY", film, 0.09))
        depth_k = n.math("SUBTRACT", 1.0, n.math("MULTIPLY", film, 0.45))
        n.set(Normal=n.bump(relief, depth_k, depth))
    else:
        n.set(Normal=n.bump(relief, 1.0, depth))
    n.set(Base_Color=colour, Roughness=rough, Specular_IOR_Level=0.5)
    return n.material


def metal(name, colour=(0.52, 0.55, 0.57), rough=(0.3, 0.52), spangle=26.0, dirt=0.35):
    """Hot-dip zinc: crystals, a dull bloom, dirt where rain does not wash."""
    n = Nodes(name)
    cell = n.add("ShaderNodeTexVoronoi", {"Scale": spangle, "Vector": n.coords()}, out=1)
    crystal = n.add("ShaderNodeSeparateColor", {0: cell})
    grime = n.ramp(n.noise(9, 8, 0.7), 0.45, 0.75)
    base = n.mix(n.math("MULTIPLY", crystal, 0.35), tuple(c * 1.12 for c in colour), tuple(c * 0.72 for c in colour))
    n.set(Base_Color=n.mix(n.math("MULTIPLY", grime, dirt), base, (0.05, 0.048, 0.045)), Metallic=1.0,
          Roughness=n.math("ADD", n.ramp(n.noise(40, 4), 0.3, 0.7, rough), n.math("MULTIPLY", crystal, 0.08)),
          Normal=n.bump(n.noise(180, 3), 0.12, 0.002))
    return n.material


def matt(name, colour, rough=0.45, grain=260.0, depth=0.0016, coat=0.0, dust=0.12):
    """Moulded plastic, rubber, powder coat: a fine grain that breaks the light, dust and handling marks."""
    n = Nodes(name)
    wear = n.ramp(n.noise(7, 9, 0.72), 0.42, 0.78)
    n.set(Base_Color=n.mix(n.math("MULTIPLY", wear, dust), colour, (0.22, 0.21, 0.2)), Roughness=n.ramp(n.noise(5, 8, 0.7), 0.3, 0.75, (rough * 0.8, min(1.0, rough * 1.3))),
          Normal=n.bump(n.noise(grain, 2), 0.35, depth), Coat_Weight=coat)
    return n.material


def flat(name, colour, rough=0.4, **more):
    n = Nodes(name)
    n.set(Base_Color=colour, Roughness=rough, **more)
    return n.material


def prop(n, key):
    return n.add("ShaderNodeAttribute", out=2, attribute_type="OBJECT", attribute_name=key)


def lamp(name, strength):
    """Lights with the object's `glow`."""
    n = Nodes(name)
    n.set(Base_Color=(0.02, 0.018, 0.01), Roughness=0.25, Emission_Color=YELLOW, Emission_Strength=n.math("MULTIPLY", prop(n, "glow"), strength))
    return n.material


def screen_picture():
    """A conversation without a word: bars for the lines, one message in yellow. Alpha says what belongs to that message."""
    w, h = 640, 1360
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rgb, own = np.zeros((h, w, 3), np.float32), np.zeros((h, w), np.float32)

    def card(x0, y0, x1, y1, r, colour, mark=0.0):
        qx, qy = np.abs(x - (x0 + x1) / 2) - (x1 - x0) / 2 + r, np.abs(y - (y0 + y1) / 2) - (y1 - y0) / 2 + r
        d = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r
        a = np.clip(0.5 - d, 0, 1)
        rgb[:] = rgb * (1 - a[..., None]) + np.array(colour, np.float32) * a[..., None]
        own[:] = own * (1 - a) + mark * a

    dim, line, pale = (0.030, 0.034, 0.037), (0.16, 0.18, 0.19), (0.45, 0.48, 0.5)
    rgb[:] = (0.0055, 0.0062, 0.0068)
    card(0, 0, w, 168, 0, (0.012, 0.0135, 0.0145))
    card(44, 74, 116, 146, 36, pale)
    card(144, 86, 330, 104, 9, pale)
    card(144, 120, 262, 132, 6, line)
    for k, (left, top, wide, rows) in enumerate(((44, 214, 380, 2), (216, 376, 380, 1), (44, 484, 440, 3))):
        card(left, top, left + wide, top + 44 + 34 * rows, 34, dim if k != 1 else (0.05, 0.056, 0.06))
        for r in range(rows):
            card(left + 34, top + 30 + 34 * r, left + wide - 40 - (90 if r == rows - 1 else 0), top + 44 + 34 * r, 7, line)
    card(110, 716, 596, 980, 46, YELLOW, 1.0)
    for r, end in enumerate((544, 520, 556, 400)):
        card(156, 764 + 48 * r, end, 784 + 48 * r, 10, (0.0, 0.0, 0.0), 1.0)
    card(44, 1220, 508, 1300, 40, dim)
    card(530, 1220, 610, 1300, 40, (0.05, 0.056, 0.06))
    card(230, 1330, 410, 1338, 4, line)
    im = bpy.data.images.new("screen", w, h, alpha=True, float_buffer=True)
    im.colorspace_settings.name = "Non-Color"
    im.pixels.foreach_set(np.concatenate([rgb, own[..., None]], 2)[::-1].astype(np.float32).ravel())
    im.pack()
    return im


def materials():
    m = {}
    m["zinc"] = metal("zinc")
    m["steel"] = metal("steel", (0.6, 0.6, 0.6), (0.18, 0.34), 60, 0.15)
    m["dark metal"] = metal("dark metal", (0.09, 0.095, 0.1), (0.28, 0.42), 80, 0.1)
    m["black"] = matt("black", (0.012, 0.0125, 0.013))
    m["rubber"] = matt("rubber", (0.008, 0.008, 0.008), 0.6, 160, 0.003)
    m["box"] = matt("box", (0.42, 0.44, 0.45), 0.42, 200, 0.0012, dust=0.3)
    m["fibre"] = matt("fibre", (0.62, 0.63, 0.62), 0.3, 90, 0.0005, 0.25, dust=0.28)
    m["glow"] = lamp("glow", 7.0)
    m["led"] = lamp("led", 5.0)
    # a solar cell: near-black silicon, silver fingers, under glass
    n = Nodes("cells")
    uv = n.add("ShaderNodeSeparateXYZ", {0: n.coords("UV")})
    v = n.add("ShaderNodeSeparateXYZ", {0: n.coords("UV")}, 1)

    def lines(s, count, width):
        return n.math("GREATER_THAN", n.math("ABSOLUTE", n.math("SUBTRACT", n.math("FRACT", n.math("MULTIPLY", s, count)), 0.5)), 0.5 - width)
    gaps = n.math("MAXIMUM", lines(uv, 4, 0.022), lines(v, 6, 0.022))
    fingers = n.math("MAXIMUM", lines(uv, 12, 0.03), n.math("MULTIPLY", lines(v, 150, 0.16), 0.35))
    n.set(Base_Color=n.mix(gaps, n.mix(fingers, (0.006, 0.0068, 0.009), (0.3, 0.31, 0.32)), (0.1, 0.1, 0.1)), Roughness=0.32, Coat_Weight=1.0, Coat_Roughness=0.035)
    m["cells"] = n.material
    # the phone's glass over its picture
    n = Nodes("screen")
    im = n.tree.nodes.new("ShaderNodeTexImage")
    im.image = screen_picture()
    lit = n.math("MULTIPLY_ADD", im.outputs[1], n.math("MULTIPLY", prop(n, "glow"), 1.15), n.math("MULTIPLY_ADD", n.math("SUBTRACT", 1.0, im.outputs[1]), n.math("MULTIPLY_ADD", prop(n, "wake"), 0.35, 0.05), 0.0))
    smudge = n.ramp(n.noise(6, 9, 0.75), 0.4, 0.75, (0.03, 0.16))
    n.set(Base_Color=(0.003, 0.003, 0.003), Roughness=smudge, Emission_Color=im.outputs[0], Emission_Strength=lit, Coat_Weight=0.5, Coat_Roughness=0.02)
    m["screen"] = n.material
    # the radio's little display: the chirp climbing, drawn as the site draws it
    n = Nodes("display")
    u, v = (n.add("ShaderNodeSeparateXYZ", {0: n.coords("UV")}, k) for k in (0, 1))
    saw = n.math("FRACT", n.math("SUBTRACT", n.math("MULTIPLY", u, 3.0), n.math("MULTIPLY", v, 1.0)))
    stroke = n.math("LESS_THAN", saw, 0.2)
    inside = n.math("MULTIPLY", n.math("LESS_THAN", n.math("ABSOLUTE", n.math("SUBTRACT", v, 0.5)), 0.3), n.math("LESS_THAN", n.math("ABSOLUTE", n.math("SUBTRACT", u, 0.5)), 0.4))
    n.set(Base_Color=(0.004, 0.004, 0.004), Roughness=0.08, Emission_Color=YELLOW, Emission_Strength=n.math("MULTIPLY", n.math("MULTIPLY", stroke, inside), n.math("MULTIPLY_ADD", prop(n, "glow"), 2.6, 0.05)))
    m["display"] = n.material
    # the town
    for k, (asset, tint, gain) in enumerate((("brick_wall_001", (1, 0.96, 0.92), 0.8), ("brick_wall_005", (1, 0.97, 0.95), 0.75), ("castle_brick_02_red", (1, 0.9, 0.85), 0.7),
                                             ("brick_wall_006", (0.95, 0.92, 0.9), 0.6), ("worn_mossy_plasterwall", (1, 1, 1), 0.7), ("dark_brick_wall", (1, 1, 1), 0.9))):
        m[f"wall{k}"] = scan(f"wall{k}", asset, 0.9 if k != 4 else 0.7, 0.012, tint, gain, wet=0.35, vary=0.25)
    m["stone"] = scan("stone", "concrete_moss", 1.2, 0.01, gain=0.8, wet=0.3, grey=0.3)
    m["ashlar"] = scan("ashlar", "concrete_moss", 1.6, 0.006, (1, 0.985, 0.97), 1.2, wet=0.15, grey=0.08)
    m["belfry"] = scan("belfry", "brick_wall_005", 1.7, 0.006, (1, 0.9, 0.84), 0.8, wet=0.2)
    m["enamel"] = matt("enamel", (0.62, 0.62, 0.59), 0.3, 40, 0.0004, 0.4, dust=0.35)
    m["ink"] = flat("ink", (0.008, 0.008, 0.009), 0.35)
    m["lead"] = metal("lead", (0.3, 0.31, 0.33), (0.4, 0.6), 40, 0.4)
    m["cobble"] = scan("cobble", "cobblestone_floor_08", 0.8, 0.02, (0.85, 0.88, 0.9), 0.55, wet=1.0)
    m["pavement"] = scan("pavement", "cobblestone_05", 1.6, 0.012, (0.9, 0.92, 0.95), 0.45, wet=0.7)
    for name, colour in (("tile red", (0.115, 0.032, 0.016)), ("tile black", (0.016, 0.017, 0.019)), ("slate", (0.035, 0.038, 0.042))):
        n = Nodes(name)
        one = n.add("ShaderNodeAttribute", out=2, attribute_name="one")
        moss = n.math("MULTIPLY", n.ramp(n.noise(5, 9, 0.7), 0.52, 0.7), n.math("MULTIPLY_ADD", one, 0.7, 0.3))
        colour = n.mix(one, tuple(c * 0.55 for c in colour), tuple(c * 1.5 for c in colour))
        n.set(Base_Color=n.mix(n.math("MULTIPLY", moss, 0.75), colour, (0.03, 0.036, 0.012)), Normal=n.bump(n.noise(60, 6, 0.7), 0.3, 0.004),
              Roughness=n.math("ADD", n.ramp(n.noise(3, 5), 0.35, 0.65, (0.4, 0.65)), n.math("MULTIPLY", moss, 0.3)), Specular_IOR_Level=0.3)
        m[name] = n.material
    m["glass"] = flat("glass", (0.004, 0.0045, 0.005), 0.04, Coat_Weight=1.0, Coat_Roughness=0.02)
    n = Nodes("window")          # a few people are up: a lamp behind a curtain, far under the signal
    curtain = n.add("ShaderNodeTexWave", {"Scale": 14.0, "Distortion": 2.0, "Vector": n.coords()}, 1)
    n.set(Base_Color=(0.01, 0.01, 0.01), Roughness=0.05, Emission_Color=(1.0, 0.56, 0.27), Emission_Strength=n.math("MULTIPLY_ADD", curtain, 0.35, 0.25))
    m["window"] = n.material
    m["frame"] = matt("frame", (0.4, 0.41, 0.4), 0.5, 120, 0.001, dust=0.4)
    m["door"] = matt("door", (0.02, 0.022, 0.024), 0.35, 90, 0.001, dust=0.3)
    # the land: forest floor, grass where it is level
    n = Nodes("land")
    where = n.coords()

    def picture(asset, part, scale, data=True):
        im = bpy.data.images.load(str(ASSETS / "textures" / asset / f"{part}.jpg"), check_existing=True)
        im.colorspace_settings.name = "Non-Color" if data else "sRGB"
        return n.add("ShaderNodeTexImage", {"Vector": n.add("ShaderNodeMapping", {"Vector": where, "Scale": (scale,) * 3})}, image=im)
    patch = n.ramp(n.noise(0.8, 7, 0.6), 0.42, 0.6)
    colour = n.mix(patch, n.mix(1.0, picture("forest_ground_04", "diff", 0.7, False), (0.22, 0.25, 0.27), "MULTIPLY"),
                   n.mix(1.0, picture("aerial_grass_rock", "diff", 0.4, False), (0.24, 0.29, 0.26), "MULTIPLY"))
    relief = n.mix(patch, picture("forest_ground_04", "disp", 0.7), picture("aerial_grass_rock", "disp", 0.4))
    colour = n.add("ShaderNodeHueSaturation", {"Color": colour, "Saturation": 0.35})      # night takes the green away
    n.set(Base_Color=colour, Specular_IOR_Level=0.0, Roughness=n.ramp(n.noise(2, 5), 0.3, 0.7, (0.6, 0.95)), Normal=n.bump(relief, 1.0, 0.07))
    m["land"] = n.material
    # the wave: light only where the front has just passed, nothing elsewhere
    n = Nodes("wave")
    along = n.add("ShaderNodeAttribute", out=2, attribute_name="along")
    behind = n.math("SUBTRACT", prop(n, "front"), along)
    tail = n.math("EXPONENT", n.math("DIVIDE", behind, -0.8))
    lit = n.math("MULTIPLY", n.math("MULTIPLY", n.math("GREATER_THAN", behind, 0.0), n.math("SUBTRACT", tail, 0.04, clamp=True)), prop(n, "glow"))
    hot = n.mix(n.ramp(behind, 0.0, 0.5), (1.0, 0.78, 0.16), YELLOW)
    light = n.add("ShaderNodeEmission", {"Color": hot, "Strength": n.math("MULTIPLY", lit, 5.5)})
    n.tree.links.new(n.add("ShaderNodeAddShader", {0: n.add("ShaderNodeBsdfTransparent"), 1: light}), n.out.inputs[0])
    n.material.cycles.emission_sampling = "NONE"      # its light on the scene comes from the lamp that flies with it
    m["wave"] = n.material
    return m


# ---------------------------------------------------------------- things
def repeater(collection, M, mast=0.62):
    """A solar repeater on its mast: (object, tip of the antenna). Origin at the mast's foot, panel to -y."""
    k = Kit()
    ZN, ST, BX, FB, RB, CE, GL, LD = range(8)
    r, top = 0.02, mast
    k.rod((0, 0, 0), (0, 0, top), r, ZN, 24)
    k.lathe((0, 0, top), (0, 0, 1), [(0, r * 1.12), (0.008, r * 1.12), (0.014, r * 0.7)], RB, 20)
    # box, in front of the mast, held by two clamps
    bz, bw, bd, bh = top - 0.25, 0.17, 0.085, 0.22
    by = -r - 0.02 - bd / 2
    k.slab(bw, bh, bd, 0.016, BX, Matrix.Translation((0, by - bd / 2, bz)))
    k.slab(bw + 0.012, bh + 0.012, 0.022, 0.02, BX, Matrix.Translation((0, by - bd / 2 - 0.02, bz)))
    k.slab(bw * 0.62, bh * 0.16, 0.003, 0.006, RB, Matrix.Translation((0, by - bd / 2 - 0.0225, bz + bh * 0.24)))
    k.slab(bw * 0.5, 0.0085, 0.003, 0.004, LD, Matrix.Translation((0, by - bd / 2 - 0.0245, bz + bh * 0.24)))
    for sx in (-1, 1):
        for sz in (-1, 1):
            k.lathe((sx * (bw / 2 - 0.013), by - bd / 2 - 0.02, bz + sz * (bh / 2 - 0.013)), (0, -1, 0), [(0, 0.0062), (0.003, 0.0062), (0.0036, 0.004), (0.0022, 0.0035)], ST, 6, False)
    for x, s in ((-0.05, 1.0), (0.0, 1.0), (0.05, 0.8)):
        k.lathe((x, by, bz - bh / 2), (0, 0, -1), [(0, 0.012 * s), (0.008, 0.012 * s), (0.0085, 0.0095 * s), (0.02, 0.0095 * s), (0.024, 0.006 * s)], RB, 12)
    for z in (bz + 0.06, bz - 0.06):
        k.box((0, -r - 0.008, z), (0.12, 0.012, 0.026), ZN)
        k.box((0, r + 0.004, z), (0.075, 0.01, 0.024), ZN)
        for sx in (-1, 1):
            k.rod((sx * 0.03, r + 0.022, z), (sx * 0.03, -r - 0.012, z), 0.0038, ST, 8)
            k.lathe((sx * 0.03, r + 0.009, z), (0, 1, 0), [(0, 0.0075), (0.006, 0.0075)], ST, 6, False)
    # panel, on a bracket above the box, leaning to the noon sun
    lean = Matrix.Translation((0, -0.115, top - 0.045)) @ Matrix.Rotation(math.radians(-38), 4, "X")
    pw, ph = 0.36, 0.25
    k.slab(pw, ph, 0.004, 0.004, ZN, lean @ Matrix.Translation((0, 0.002, 0)), 2, CE)
    for c, s in (((0, 0.004, ph / 2), (pw + 0.016, 0.02, 0.01)), ((0, 0.004, -ph / 2), (pw + 0.016, 0.02, 0.01)), ((pw / 2, 0.004, 0), (0.01, 0.02, ph)), ((-pw / 2, 0.004, 0), (0.01, 0.02, ph))):
        k.box(lean @ Vector(c), s, ST, lean.to_3x3())
    for sx in (-1, 1):
        k.box(lean @ Vector((sx * 0.055, 0.02, 0)), (0.014, 0.014, ph * 0.86), ZN, lean.to_3x3())
        k.rod(lean @ Vector((sx * 0.055, 0.026, 0.03)), (sx * 0.012, 0.0, top - 0.03), 0.0055, ZN, 10)
        k.rod(lean @ Vector((sx * 0.055, 0.026, -0.08)), (sx * 0.012, 0.0, top - 0.115), 0.0055, ZN, 10)
    k.box((0, 0, top - 0.03), (0.05, 0.05, 0.02), ZN)
    k.box((0, 0, top - 0.115), (0.05, 0.05, 0.02), ZN)
    # antenna on an arm, clear of the panel
    ax, az = 0.115, top - 0.1
    k.box((ax / 2, 0.012, az), (ax + 0.03, 0.02, 0.02), ZN)
    k.lathe((ax, 0.012, az - 0.02), (0, 0, 1), [(0, 0.0085), (0.01, 0.0085), (0.0105, 0.013), (0.036, 0.013), (0.0365, 0.0105), (0.05, 0.0105), (0.05, 0.0135), (0.1, 0.0135), (0.102, 0.0115)], ST, 20)
    k.lathe((ax, 0.012, az + 0.08), (0, 0, 1), [(0, 0.0112), (0.44, 0.0098), (0.452, 0.007), (0.457, 0.002)], FB, 20)
    k.lathe((ax, 0.012, az + 0.0815), (0, 0, 1), [(0, 0.0150), (0.012, 0.0150)], GL, 24)
    tip = Vector((ax, 0.012, az + 0.36))
    k.tube(curve([(ax, 0.012, az - 0.02), (ax, 0.01, az - 0.075), (ax - 0.02, -0.02, az - 0.2), (0.085, by + 0.01, bz - bh / 2 - 0.055), (0.05, by, bz - bh / 2 - 0.05), (0.05, by, bz - bh / 2 - 0.02)]), 0.0046, RB)
    k.tube(curve([(-0.05, -0.085, top - 0.09), (-0.075, -0.05, top - 0.16), (-0.1, by, bz), (-0.085, by, bz - bh / 2 - 0.05), (-0.05, by, bz - bh / 2 - 0.05), (-0.05, by, bz - bh / 2 - 0.02)]), 0.0036, RB)
    ob = k.done("repeater", collection, [M[x] for x in ("zinc", "steel", "box", "fibre", "rubber", "cells", "glow", "led")], 0.0018)
    return ob, tip


def phone(collection, M, at):
    k = Kit()
    k.slab(0.74, 1.52, 0.082, 0.1, 0, n=14)
    k.box((0.375, 0.04, 0.32), (0.012, 0.03, 0.2), 0)
    k.box((-0.375, 0.04, 0.36), (0.012, 0.03, 0.12), 0)
    k.box((-0.375, 0.04, 0.18), (0.012, 0.03, 0.12), 0)
    k.done("phone", collection, [M["dark metal"]], 0.012, at, 3)
    k = Kit()
    k.slab(0.705, 1.485, 0.006, 0.084, 0, Matrix.Translation((0, -0.0035, 0)), 14)
    k.done("phone glass", collection, [M["glass"]], 0.002, at)
    k = Kit()
    k.slab(0.672, 1.45, 0.001, 0.07, 0, Matrix.Translation((0, -0.0046, 0)), 14, 0)
    return k.done("phone screen", collection, [M["screen"]], at=at)


def radio(collection, M, at):
    """The small radio beside the phone: (display, tip of its antenna)."""
    k = Kit()
    BL, DK, RB, ST = range(4)
    w, h, d = 0.5, 0.86, 0.2
    k.slab(w, h, d, 0.07, BL, n=10)
    k.slab(w - 0.07, h - 0.08, 0.012, 0.05, DK, Matrix.Translation((0, -0.01, 0)), 8)
    k.slab(0.36, 0.25, 0.008, 0.02, BL, Matrix.Translation((0, -0.017, 0.2)), 4)
    for x in (-0.1, 0.1):
        k.slab(0.13, 0.07, 0.016, 0.03, RB, Matrix.Translation((x, -0.024, -0.06)), 6)
    for i in range(5):
        k.slab(0.24, 0.012, 0.004, 0.005, RB, Matrix.Translation((0, -0.0125, -0.2 - 0.032 * i)), 3)
    for sx in (-1, 1):
        for sz in (-1, 1):
            k.lathe((sx * 0.18, -0.01, sz * 0.345), (0, -1, 0), [(0, 0.017), (0.005, 0.017), (0.006, 0.011), (0.002, 0.009)], ST, 6, False)
    x, y, z = 0.13, d / 2, h / 2
    ring = [(0, 0.05), (0.012, 0.05), (0.014, 0.042)]
    for i in range(6):
        ring += [(0.018 + 0.012 * i, 0.046), (0.024 + 0.012 * i, 0.046), (0.027 + 0.012 * i, 0.042)]
    k.lathe((x, y, z), (0, 0, 1), ring, ST, 28)
    k.lathe((x, y, z + 0.09), (0, 0, 1), [(0, 0.043), (0.02, 0.046), (0.1, 0.043), (0.62, 0.032), (0.655, 0.026), (0.67, 0.012)], RB, 28)
    k.lathe((-0.14, y, z), (0, 0, 1), [(0, 0.04), (0.05, 0.04), (0.056, 0.034)], RB, 24)
    k.tube(curve([(-0.25, y, 0.34), (-0.31, y - 0.02, 0.3), (-0.36, y - 0.05, 0.05), (-0.33, y - 0.1, -0.3), (-0.2, y - 0.2, -0.40), (0.05, y - 0.27, -0.41), (0.2, y - 0.3, -0.415)], 14), 0.012, RB)
    k.done("radio", collection, [M[m] for m in ("black", "dark metal", "rubber", "steel")], 0.006, at, 3)
    k = Kit()
    k.slab(0.32, 0.21, 0.001, 0.008, 0, Matrix.Translation((0, -0.0182, 0.2)), 3, 0)
    display = k.done("radio display", collection, [M["display"]], at=at)
    k = Kit()
    k.lathe((-0.14, -0.01, 0.375), (0, -1, 0), [(0, 0.013), (0.006, 0.011), (0.009, 0.005)], 0, 16)
    led = k.done("radio led", collection, [M["led"]], at=at)
    return display, led, at @ Vector((x, y, z + 0.76))


def tiles(kind, w, slope, rng):
    """One side of a roof in real tiles, laid in the plane (x across, y up the slope, z out): vertices, faces, a number per tile."""
    if kind == "slate":
        tw, tl, show = 0.024, 0.044, 0.02
        px = np.array([0, 1, 1, 0]) * tw * 0.94
        shape = np.array([[px[i], y, 0.0022 if y == 0 else 0.0004] for y in (0, tl) for i in (0, 1)] + [[px[i], 0, 0.0] for i in (0, 1)])
        quads = np.array([[0, 1, 3, 2], [4, 5, 1, 0]])
    else:
        tw, tl, show = 0.03, 0.05, 0.036
        u = np.linspace(0, 1, 8)
        wave = 0.0048 * np.sin(2 * np.pi * u) + 0.0026 * np.cos(4 * np.pi * u)
        rows = [np.c_[u * tw * 1.08, np.full(8, y), wave + lift] for y, lift in ((0, 0.0), (0, 0.0052), (tl, 0.0008))]
        shape = np.concatenate(rows)
        quads = np.array([[r * 8 + i, r * 8 + i + 1, (r + 1) * 8 + i + 1, (r + 1) * 8 + i] for r in range(2) for i in range(7)])
    nx, ny = int(w / tw), int(slope / show)
    i, j = np.meshgrid(np.arange(nx + 1), np.arange(ny + 1))
    i, j = i.ravel(), j.ravel()
    n = len(i)
    x = i * tw + (j % 2) * tw / 2 * (kind == "slate") - tw / 2
    turn = rng.normal(0, 0.018, n)
    v = np.repeat(shape[None], n, 0)
    vx = v[..., 0] * np.cos(turn)[:, None] - v[..., 1] * np.sin(turn)[:, None]
    vy = v[..., 0] * np.sin(turn)[:, None] + v[..., 1] * np.cos(turn)[:, None]
    v = np.stack([vx + x[:, None], vy + (j * show)[:, None], v[..., 2] + rng.normal(0.004, 0.0009, n)[:, None]], -1)
    v[..., 0] = np.clip(v[..., 0], -0.004, w + 0.004)
    v[..., 1] = np.minimum(v[..., 1], slope)
    faces = (quads[None] + (np.arange(n) * len(shape))[:, None, None]).reshape(-1, 4)
    return v.reshape(-1, 3), faces, np.repeat(rng.random(n), len(shape))


def house(name, collection, M, seed, w, d, h, rise, gable, wall, roof, chimney=True):
    """A town house, front on y = 0 towards -y, w wide. gable: "steps" and "point" face the street, "eaves" turns the roof's side to it."""
    rng, nrng = random.Random(seed), np.random.default_rng(seed)
    k = Kit()
    WA, ST, GL, FR, DO, ZN, WI = range(7)
    thick = 0.022
    floors = 3 if h > 0.95 else 2
    cols = max(2, round(w / 0.24))
    pitch, ww, wh = w / cols, 0.105, 0.17
    holes, door = [], rng.randrange(cols)
    for f in range(floors):
        z0 = 0.05 + f * h / floors
        for c in range(cols):
            x = (c + 0.5) * pitch
            holes.append((x - 0.055, x + 0.055, 0.0, 0.235, "door") if f == 0 and c == door else (x - ww / 2, x + ww / 2, z0 + 0.03, z0 + 0.03 + wh * (1 - 0.12 * f), "window"))
    if gable != "eaves" and rise > 0.3:
        holes.append((w / 2 - 0.04, w / 2 + 0.04, h + 0.06, h + 0.18, "window"))
    # the front, cut in panels around the openings
    top = lambda x: h if gable == "eaves" else h + rise * (1 - abs(2 * x / w - 1))
    xs = sorted({0, w, w / 2, *(v for a in holes for v in a[:2])})
    zs = sorted({0, h, *(v for a in holes for v in a[2:4])})
    for x0, x1 in zip(xs, xs[1:]):
        for z0, z1 in zip(zs, zs[1:]):
            if any(a[0] <= x0 + 1e-6 and x1 <= a[1] + 1e-6 and a[2] <= z0 + 1e-6 and z1 <= a[3] + 1e-6 for a in holes):
                continue
            hi0, hi1 = min(z1, top(x0)), min(z1, top(x1))
            if max(hi0, hi1) <= z0 + 1e-6:
                continue
            pts = [(x0, 0, z0), (x1, 0, z0), (x1, 0, max(hi1, z0)), (x0, 0, max(hi0, z0))]
            pts = [p for i, p in enumerate(pts) if (Vector(p) - Vector(pts[i - 1])).length > 1e-6]
            if len(pts) > 2:
                k.poly(pts, WA)
    if gable != "eaves":          # what stands over the last cut, up to the point
        zt = zs[-1]
        cut = [w / 2 * (zt - h) / rise, w - w / 2 * (zt - h) / rise]
        k.poly([(cut[0], 0, zt), (cut[1], 0, zt), (w / 2, 0, h + rise)], WA)
    for x0, x1, z0, z1, what in holes:
        for a, b in (((x0, z0), (x1, z0)), ((x1, z0), (x1, z1)), ((x1, z1), (x0, z1)), ((x0, z1), (x0, z0))):
            k.poly([(a[0], 0, a[1]), (b[0], 0, b[1]), (b[0], thick, b[1]), (a[0], thick, a[1])], WA)
        if what == "door":
            k.poly([(x0, thick, z0), (x1, thick, z0), (x1, thick, z1), (x0, thick, z1)], DO)
            for z in (0.06, 0.15):
                k.box(((x0 + x1) / 2, thick, z), (0.07, 0.008, 0.07), DO)
            k.box(((x0 + x1) / 2, -0.012, 0.004), (0.14, 0.05, 0.014), ST)
        else:
            k.poly([(x0, thick, z0), (x1, thick, z0), (x1, thick, z1), (x0, thick, z1)], WI if rng.random() < 0.24 else GL)
            for x in (x0 + 0.005, x1 - 0.005, (x0 + x1) / 2):
                k.box((x, thick - 0.004, (z0 + z1) / 2), (0.009, 0.01, z1 - z0), FR)
            for z in (z0 + 0.005, z1 - 0.005, z0 + (z1 - z0) * 0.66):
                k.box(((x0 + x1) / 2, thick - 0.004, z), (x1 - x0, 0.01, 0.009), FR)
            k.box(((x0 + x1) / 2, -0.004, z0 - 0.007), (x1 - x0 + 0.024, 0.03, 0.014), ST)
            k.box(((x0 + x1) / 2, 0.001, z1 + 0.012), (x1 - x0 + 0.02, 0.012, 0.022), ST)
    k.box((w / 2, -0.002, 0.018), (w, 0.012, 0.036), ST)
    # sides and back
    for x in (0, w):
        side = [(x, 0, 0), (x, d, 0), (x, d, h), (x, 0, h)] if gable != "eaves" else [(x, 0, 0), (x, d, 0), (x, d, h), (x, d / 2, h + rise), (x, 0, h)]
        k.poly(side, WA)
    k.poly([(0, d, 0), (w, d, 0), (w, d, h), *([(w / 2, d, h + rise)] if gable != "eaves" else []), (0, d, h)], WA)
    if gable == "steps":
        n = 5
        for i in range(n):
            x0 = w / 2 * i / n
            z1 = h + rise * (i + 1) / n + 0.03
            for x in (x0 + w / 4 / n, w - x0 - w / 4 / n):
                k.box((x, 0.022, (h + z1) / 2 - 0.02), (w / 2 / n + 0.001, 0.05, z1 - h + 0.04), WA)
                k.box((x, 0.022, z1 + 0.004), (w / 2 / n + 0.014, 0.066, 0.012), ST)
        k.box((w / 2, 0.022, h + rise + 0.05), (0.05, 0.05, 0.06), WA)
        k.box((w / 2, 0.022, h + rise + 0.084), (0.066, 0.066, 0.012), ST)
    # chimney and its pots
    if chimney:
        cx, cy = (w * 0.24, d * 0.62) if gable != "eaves" else (w * 0.82, d * 0.62)
        cz = h + rise + 0.1
        k.box((cx, cy, (h + cz) / 2), (0.085, 0.075, cz - h), WA)
        k.box((cx, cy, cz + 0.004), (0.103, 0.093, 0.014), ST)
        for s in (-0.02, 0.02):
            k.lathe((cx + s, cy, cz + 0.01), (0, 0, 1), [(0, 0.014), (0.03, 0.0125), (0.034, 0.0145), (0.04, 0.0145), (0.0405, 0.0095), (0.02, 0.0095)], DO, 12)
    # gutters and a downpipe
    def gutter(a, b):
        a, b = Vector(a), Vector(b)
        side = (b - a).cross(Vector((0, 0, 1))).normalized() * 0.013
        arc = [(side * math.cos(t) - Vector((0, 0, 0.013)) * math.sin(t)) for t in (math.pi * i / 7 for i in range(8))]
        for p, q in zip(arc, arc[1:]):
            k.poly([a + p, b + p, b + q, a + q], ZN)
    if gable == "eaves":
        gutter((0, -0.018, h + 0.004), (w, -0.018, h + 0.004))
        k.tube(curve([(w - 0.02, -0.018, h - 0.008), (w - 0.02, -0.012, h - 0.04), (w - 0.02, -0.01, h - 0.08), (w - 0.02, -0.01, 0.03)], 8), 0.0075, ZN, 8)
    body = k.done(name, collection, [M[wall], M["stone"], M["glass"], M["frame"], M["door"], M["zinc"], M["window"]], 0.0022, segments=1)
    # the roof
    run = (w / 2 if gable != "eaves" else d / 2)
    over = 0.02 if gable == "eaves" else 0.008
    slope = math.hypot(run + over, rise * (run + over) / run)
    v, f, one = tiles("slate" if roof == "slate" else "pan", d if gable != "eaves" else w, slope, nrng)
    a = math.atan2(rise, run)
    vs, fs, ones = [], [], []
    for s in (0, 1):
        along, up, out = v[:, 0], v[:, 1], v[:, 2]
        across, z = -over + up * math.cos(a) - out * math.sin(a), h - over * rise / run + up * math.sin(a) + out * math.cos(a)
        if gable != "eaves":
            p = np.c_[across if s == 0 else w - across, along if s else d - along, z]
        else:
            p = np.c_[along if s == 0 else w - along, across if s == 0 else d - across, z]
        vs.append(p)
        fs.append(f + s * len(v))
        ones.append(one)
    top_ob = grid_mesh(name + " roof", np.concatenate(vs), np.concatenate(fs), collection, [M[roof]], roof != "slate", {"one": np.concatenate(ones)})
    # what lies under the tiles, and the ridge
    k = Kit()
    if gable != "eaves":
        k.poly([(0, 0, h), (0, d, h), (w / 2, d, h + rise), (w / 2, 0, h + rise)], 0).poly([(w, 0, h), (w, d, h), (w / 2, d, h + rise), (w / 2, 0, h + rise)], 0)
        ridge = [(Vector((w / 2, y, h + rise + 0.004)), Vector((0, 1, 0))) for y in np.arange(0.045, d, 0.062)]
    else:
        k.poly([(0, 0, h), (w, 0, h), (w, d / 2, h + rise), (0, d / 2, h + rise)], 0).poly([(0, d, h), (w, d, h), (w, d / 2, h + rise), (0, d / 2, h + rise)], 0)
        ridge = [(Vector((x, d / 2, h + rise + 0.004)), Vector((1, 0, 0))) for x in np.arange(0.0, w - 0.03, 0.062)]
    for p, t in ridge:
        k.lathe(p, t, [(0, 0.017), (0.012, 0.0165), (0.013, 0.0145), (0.066, 0.0135)], 0, 10)
    under = k.done(name + " ridge", collection, [M[roof]])
    return [body, top_ob, under]


def ogive(x, z, w, h):
    """The outline of a pointed opening, w wide, its arch springing h above the sill (x, z), as (x, z) points."""
    side = [(w * math.cos(t) - w / 2, h + w * math.sin(t)) for t in np.linspace(0, math.pi / 3, 9)]
    return [(x + px, z + pz) for px, pz in [(-w / 2, 0), (w / 2, 0), *side, *((-px, pz) for px, pz in side[-2::-1])]]


NUMERALS = ("XII", "I", "II", "III", "IIII", "V", "VI", "VII", "VIII", "IX", "X", "XI")      # four strokes at four: the clockmakers' way


def clock(k, t, r, hour=9, minute=52):
    """A church dial on the plane y = 0 of the frame t, r wide: enamel, minute track, Roman hours with their feet to the centre, two hands."""
    ST, FACE, INK, ZN = range(4)
    out = (t.to_3x3() @ Vector((0, -1, 0))).normalized()
    k.lathe(t @ Vector((0, 0.01, 0)), out, [(0, r * 1.2), (0.026, r * 1.2), (0.034, r * 1.15), (0.034, r * 1.09), (0.022, r * 1.04), (0.022, r)], ST, 64)
    k.lathe(t @ Vector((0, 0, 0)), out, [(0, r * 1.03), (0.013, r * 1.03), (0.0135, r * 1.02)], FACE, 64)

    def bar(p, q, w0, w1, y):
        """A flat stroke from p to q in the plane of the dial."""
        p, q = Vector((p[0], 0, p[1])), Vector((q[0], 0, q[1]))
        n = Vector((0, 1, 0)).cross(q - p).normalized()
        lift = Vector((0, -y, 0))
        front = [p + n * w0 / 2, q + n * w1 / 2, q - n * w1 / 2, p - n * w0 / 2]
        k.poly([t @ (c + lift) for c in front], INK)
        for c, d in zip(front, front[1:] + front[:1]):
            k.poly([t @ (c + lift), t @ (d + lift), t @ (d + lift + Vector((0, 0.003, 0))), t @ (c + lift + Vector((0, 0.003, 0)))], INK)
    around = lambda a, q: (q * math.sin(a), q * math.cos(a))
    for q in (0.985, 0.90, 0.62):
        for i in range(96):
            bar(around(2 * math.pi * i / 96, r * q), around(2 * math.pi * (i + 1.02) / 96, r * q), r * 0.016, r * 0.016, 0.0145)
    for i in range(60):
        a = 2 * math.pi * i / 60
        bar(around(a, r * 0.90), around(a, r * 0.985), *(2 * [r * (0.045 if i % 5 == 0 else 0.016)]), 0.0145)
    wide = {"I": 0.075, "V": 0.15, "X": 0.15}
    for h, word in enumerate(NUMERALS):
        a, at = 2 * math.pi * h / 12, -sum(wide[c] for c in word) / 2
        spin = lambda x, z: (r * (x * math.cos(a) + z * math.sin(a)), r * (z * math.cos(a) - x * math.sin(a)))
        for c in word:
            mid, half = at + wide[c] / 2, wide[c] * 0.34
            for x0, x1, w in {"I": ((0, 0, 0.044),), "V": ((-half, 0, 0.046), (half, 0, 0.022)), "X": ((-half, half, 0.046), (half, -half, 0.022))}[c]:
                bar(spin(mid + x0, 0.865), spin(mid + x1, 0.655), r * w, r * w, 0.0145)
            for z in (0.865, 0.655):          # the serifs
                foot = 0.02 if c == "V" and z < 0.7 else half + 0.028 if c != "I" else 0.034
                bar(spin(mid - foot, z), spin(mid + foot, z), r * 0.014, r * 0.014, 0.0147)
            at += wide[c]
    for a, long, w, y in ((2 * math.pi * (hour + minute / 60) / 12, 0.56, 0.075, 0.021), (2 * math.pi * minute / 60, 0.88, 0.05, 0.026)):
        for p, q, w0, w1 in ((-0.22, -0.1, w * 1.7, w * 0.9), (-0.1, long * 0.62, w * 0.8, w * 0.8), (long * 0.62, long * 0.76, w * 0.8, w * 2.1), (long * 0.76, long, w * 2.1, w * 0.1)):
            bar(around(a, r * p), around(a, r * q), r * w0, r * w1, y)
    k.lathe(t @ Vector((0, 0, 0)), out, [(0.012, r * 0.055), (0.03, r * 0.055), (0.033, r * 0.03)], ZN, 20)


def tower(collection, M):
    """The church tower over the roofs: brick and white stone, sound louvres, a clock on each side, a slated spire and its cock."""
    k, dials, nrng = Kit(), Kit(), np.random.default_rng(5)
    WA, ST, RO, GL, ZN = range(5)
    w, tall = 0.62, 2.42
    half = w / 2
    openings = [(-0.125, 1.3, 0.15, 0.40), (0.125, 1.3, 0.15, 0.40), (0, 0.5, 0.13, 0.42)]
    for a in range(4):
        t = Matrix.Rotation(a * math.pi / 2, 4, "Z") @ Matrix.Translation((0, -half, 0))
        turn = t.to_3x3()
        loops = [[(-half, 0), (half, 0), (half, tall), (-half, tall)], *(ogive(*o) for o in openings)]
        edges = []
        for loop in loops:
            v = [k.bm.verts.new(t @ Vector((x, 0, z))) for x, z in loop]
            edges += [k.bm.edges.new(e) for e in zip(v, v[1:] + v[:1])]
        k._tag([f for f in bmesh.ops.triangle_fill(k.bm, use_beauty=True, use_dissolve=False, edges=edges)["geom"] if isinstance(f, bmesh.types.BMFace)], WA)
        for (x, z, ow, oh), loop in zip(openings, loops[1:]):
            deep = 0.07
            for (x0, z0), (x1, z1) in zip(loop, loop[1:] + loop[:1]):
                k.poly([t @ Vector(c) for c in ((x0, 0, z0), (x1, 0, z1), (x1, deep, z1), (x0, deep, z0))], ST)
            k.poly([t @ Vector((px, deep, pz)) for px, pz in loop], GL)
            # the stone round the opening, in blocks
            cx, cz = x, z + oh * 0.6
            for i, ((x0, z0), (x1, z1)) in enumerate(zip(loop[1:], loop[2:] + loop[:1])):
                long = math.hypot(x1 - x0, z1 - z0)
                for j in range(max(1, round(long / 0.055))):
                    n = max(1, round(long / 0.055))
                    p = Vector((x0 + (x1 - x0) * (j + 0.5) / n, 0, z0 + (z1 - z0) * (j + 0.5) / n))
                    e = Vector((x1 - x0, 0, z1 - z0)).normalized()
                    o = Vector((e.z, 0, -e.x))
                    o = o if o.dot(p - Vector((cx, 0, cz))) > 0 else -o
                    reach = 0.034 + 0.016 * (j % 2 if n > 1 else 0)
                    k.box(t @ (p + o * reach / 2 + Vector((0, -0.002, 0))), (long / n - 0.0015, 0.018, reach), ST, turn @ Matrix((e, Vector((0, 1, 0)), o)).transposed())
            k.box(t @ Vector((x, -0.008, z - 0.012)), (ow + 0.09, 0.05, 0.024), ST, turn)
            # the louvres, that let the bells out and keep the rain off
            if z > 1:
                tip = oh + ow * 0.866
                for i in range(12):
                    zz = (i + 0.5) * tip / 12
                    wide = ow if zz < oh else 2 * (math.sqrt(max(0, ow * ow - (zz - oh) ** 2)) - ow / 2)
                    if wide > 0.02:
                        k.box(t @ Vector((x, 0.028, z + zz)), (wide - 0.002, 0.05, 0.005), RO, turn @ Matrix.Rotation(math.radians(38), 3, "X"))
            else:
                k.box(t @ Vector((x, 0.045, z + 0.26)), (0.012, 0.02, 0.52), ST, turn)
        # corbels under the cornice
        for i in range(11):
            k.box(t @ Vector((-half + (i + 0.5) * w / 11, -0.012, 2.338)), (0.024, 0.032, 0.042), ST, turn)
        # quoins
        for i in range(34):
            z = 0.13 + (i + 0.5) * 0.0655
            for s in (-1, 1):
                long = 0.1 if (i + a) % 2 == (s > 0) else 0.06
                k.box(t @ Vector((s * (half - long / 2 + 0.0015), 0.004, z)), (long, 0.014, 0.0635), ST, turn)
        # buttresses in two lifts, each with its sloped cap
        for s in (-1, 1):
            for z0, z1, reach in ((0, 0.72, 0.12), (0.72, 1.12, 0.07)):
                x = s * (half - 0.055)
                k.box(t @ Vector((x, -reach / 2, (z0 + z1) / 2)), (0.09, reach, z1 - z0), WA, turn)
                k.box(t @ Vector((x, -reach / 2 + 0.006, z1 + 0.022)), (0.1, reach * 1.35, 0.014), ST, turn @ Matrix.Rotation(math.radians(32), 3, "X"))
        clock(dials, t @ Matrix.Translation((0, 0, 2.145)), 0.15)
    # plinth, string courses, cornice
    for z, reach, high in ((0.05, 0.03, 0.1), (0.115, 0.018, 0.03), (1.16, 0.016, 0.02), (1.185, 0.026, 0.018), (1.93, 0.016, 0.02), (1.955, 0.026, 0.018), (2.37, 0.03, 0.022), (2.395, 0.045, 0.026), (2.418, 0.034, 0.014)):
        k.box((0, 0, z), (w + 2 * reach, w + 2 * reach, high), ST)
    for sx in (-1, 1):
        for sy in (-1, 1):
            c = Vector((sx * (half - 0.035), sy * (half - 0.035), 2.42))
            k.box(c + Vector((0, 0, 0.07)), (0.085, 0.085, 0.14), ST).box(c + Vector((0, 0, 0.145)), (0.105, 0.105, 0.016), ST)
            k.lathe(c + Vector((0, 0, 0.15)), (0, 0, 1), [(0, 0.052), (0.03, 0.04), (0.24, 0.004)], RO, 8, False)
            k.lathe(c + Vector((0, 0, 0.38)), (0, 0, 1), [(0, 0.004), (0.008, 0.012), (0.016, 0.012), (0.024, 0.004), (0.06, 0.002)], ZN, 12)
    # the spire: eight sides, really slated, lead on the hips
    ring = lambda q, z: [Vector((q * math.cos(b), q * math.sin(b), z)) for b in (math.pi / 8 + math.pi / 4 * i for i in range(8))]
    skirt = [(2.425, 0.385), (2.50, 0.345), (2.60, 0.275), (2.72, 0.215), (2.84, 0.185)]
    needle = [(3.10, 0.225), (3.15, 0.185), (3.24, 0.135), (3.40, 0.098), (4.02, 0.008)]
    vs, fs, ones, count = [], [], [], 0
    for part in (skirt, needle):
        rings = [ring(q, z) for z, q in part]
        for r0, r1 in zip(rings, rings[1:]):
            for i in range(8):
                p, q, m, n = r0[i], r0[(i + 1) % 8], r1[i], r1[(i + 1) % 8]
                k.poly([p, q, n, m], RO)
                long, up = (q - p).length, (m + n) / 2 - (p + q) / 2
                slope, inset = up.length, (long - (n - m).length) / 2
                ex, ey = (q - p).normalized(), up.normalized()
                ez = ex.cross(ey)
                v, f, one = tiles("slate", long, slope, nrng)
                edge = inset * v[:, 1].clip(0, slope) / slope
                x = np.minimum(np.maximum(v[:, 0], edge), long - edge)
                vs.append(np.array(p) + x[:, None] * np.array(ex) + v[:, 1:2] * np.array(ey) + v[:, 2:3] * np.array(ez))
                fs.append(f + count)
                ones.append(one)
                count += len(v)
        for i in range(8):
            k.tube([r[i] for r in rings], 0.0065, ZN, 8)
        k.poly(rings[0][::-1], RO)
    # the lantern between the two
    for i, (p, q) in enumerate(zip(ring(0.165, 2.84), ring(0.165, 3.1))):
        k.box((p + q) / 2, (0.034, 0.034, 0.26), ST, Matrix.Rotation(math.pi / 8 + math.pi / 4 * i, 3, "Z"))
    k.lathe((0, 0, 2.835), (0, 0, 1), [(0, 0.2), (0.02, 0.2), (0.024, 0.17)], ZN, 32)
    k.lathe((0, 0, 2.84), (0, 0, 1), [(0, 0.1), (0.26, 0.1)], GL, 16)
    k.lathe((0, 0, 3.07), (0, 0, 1), [(0, 0.17), (0.012, 0.2), (0.035, 0.22)], ST, 32)
    # ball, cross and cock
    k.lathe((0, 0, 4.0), (0, 0, 1), [(0, 0.008), (0.012, 0.024), (0.026, 0.03), (0.04, 0.024), (0.052, 0.006)], ZN, 20)
    k.rod((0, 0, 4.03), (0, 0, 4.42), 0.0055, ZN, 10)
    k.rod((-0.075, 0, 4.22), (0.075, 0, 4.22), 0.005, ZN, 10)
    for x, z in ((-0.078, 4.22), (0.078, 4.22)):
        k.lathe((x, 0, z - 0.009), (0, 0, 1), [(0, 0.002), (0.005, 0.009), (0.013, 0.009), (0.018, 0.002)], ZN, 12)
    cock = [(-0.012, 0), (0.014, 0), (0.03, 0.018), (0.036, 0.04), (0.03, 0.062), (0.044, 0.066), (0.03, 0.074), (0.028, 0.086), (0.018, 0.084), (0.012, 0.072), (0.004, 0.05), (-0.014, 0.042), (-0.028, 0.056), (-0.036, 0.08), (-0.052, 0.082), (-0.06, 0.06), (-0.05, 0.036), (-0.034, 0.014)]
    for y in (-0.0035, 0.0035):
        k.poly([(x, y, 4.42 + z) for x, z in cock], ZN)
    for (x0, z0), (x1, z1) in zip(cock, cock[1:] + cock[:1]):
        k.poly([(x0, -0.0035, 4.42 + z0), (x1, -0.0035, 4.42 + z1), (x1, 0.0035, 4.42 + z1), (x0, 0.0035, 4.42 + z0)], ZN)
    return [k.done("tower", collection, [M[m] for m in ("belfry", "ashlar", "slate", "glass", "lead")], 0.002, segments=1),
            dials.done("clocks", collection, [M[m] for m in ("ashlar", "enamel", "ink", "lead")]),
            grid_mesh("spire", np.concatenate(vs), np.concatenate(fs), collection, [M["slate"]], False, {"one": np.concatenate(ones)})]


# ---------------------------------------------------------------- the world
def load_models(names):
    """The meshes of a scan set: name -> [object], as they were laid out by their author."""
    out = {}
    for name in names:
        file = ASSETS / "models" / name / f"{name}.blend"
        with bpy.data.libraries.load(str(file), link=False) as (have, take):
            take.objects = list(have.objects)
        out[name] = [o for o in take.objects if o and o.type == "MESH" and not re.search(r"LOD[1-9]|twig|needle|trunk|dead|geometry_nodes", o.name)]
    for m in {slot.material for obs in out.values() for o in obs for slot in o.material_slots if slot.material}:      # night takes the green away
        for node in [x for x in m.node_tree.nodes if x.type == "TEX_IMAGE" and x.image and x.image.colorspace_settings.name == "sRGB"]:
            grey = m.node_tree.nodes.new("ShaderNodeHueSaturation")
            grey.inputs["Saturation"].default_value, grey.inputs["Value"].default_value = 0.5, 0.75
            ends = [link.to_socket for link in node.outputs[0].links]
            m.node_tree.links.new(node.outputs[0], grey.inputs["Color"])
            for end in ends:
                m.node_tree.links.new(grey.outputs[0], end)
    for im in bpy.data.images:      # the files' own pictures, wherever they were packed
        if im.source == "FILE" and not im.packed_file and not Path(bpy.path.abspath(im.filepath)).exists():
            say("missing", im.name, im.filepath)
    return out


def say(*what):
    print("JOURNEY", *what, flush=True)


def measured(ob):
    """(height, middle of the foot) of a scan, in its own units."""
    box = np.array([ob.matrix_world.to_3x3() @ Vector(c) for c in ob.bound_box])
    return max(1e-6, float(np.ptp(box[:, 2]))), Vector((*box[:, :2].mean(0), box[:, 2].min()))


def plant(source, collection, x, y, z, size, turn, lean=0.0, by="height"):
    tall, foot = measured(source)
    k = size / (tall if by == "height" else max(source.dimensions.x, source.dimensions.y, 1e-6))
    ob = bpy.data.objects.new(source.name, source.data)
    ob.matrix_world = Matrix.Translation((x, y, z)) @ Matrix.Rotation(turn, 4, "Z") @ Matrix.Rotation(lean, 4, "X") @ Matrix.Scale(k, 4) @ Matrix.Translation(-foot) @ source.matrix_world.to_3x3().to_4x4()
    collection.objects.link(ob)
    return ob


def world_tile(M):
    """Everything that does not move, for one tile."""
    tile = bpy.data.collections.new("tile")
    rng = random.Random(3)
    # land
    nx, ny = 1000, 940
    xs, ys = np.linspace(-15, 15, nx + 1), np.linspace(-6, STEP - 6, ny + 1)
    X, Y = np.meshgrid(xs, ys)
    Z = height(X, Y)
    i, j = np.meshgrid(np.arange(nx), np.arange(ny))
    a = (j * (nx + 1) + i).ravel()
    grid_mesh("land", np.c_[X.ravel(), Y.ravel(), Z.ravel()], np.c_[a, a + 1, a + nx + 2, a + nx + 1], tile, [M["land"]])
    # streets
    k = Kit()
    for x, w in ((0, 0.66), (-2.35, 0.5), (2.55, 0.5), (4.95, 0.46), (-4.75, 0.46)):
        k.box((x, 8.3, 0.0), (w, 11.0, 0.012), 0)
    for x in (-0.4, 0.4):
        k.box((x, 8.3, 0.008), (0.15, 11.0, 0.026), 1)
    k.box((0, 2.86, 0.0), (11.6, 0.26, 0.014), 1)
    k.done("streets", tile, [M["cobble"], M["pavement"]], 0.004)
    # houses: a few models, laid in rows
    shelf = bpy.data.collections.new("houses")
    walls, roofs = [f"wall{i}" for i in range(6)], ["tile red", "tile black", "slate", "tile red", "tile black"]
    kinds = []
    for s in range(12):
        gable = ("steps", "eaves", "point", "eaves", "steps", "eaves")[s % 6]
        w = (0.52, 0.74, 0.5, 0.62, 0.56, 0.7)[s % 6]
        kinds.append((w, house(f"house{s}", shelf, M, s, w, 0.86, 0.72 + 0.09 * (s % 4), 0.36 + 0.05 * (s % 3), gable, walls[(s * 5 + 1) % 6], roofs[(s * 3) % 5])))

    def lay(parts, x, y, turn, k=1.0):
        for p in parts:
            ob = bpy.data.objects.new(p.name, p.data)
            for m in p.modifiers:
                b = ob.modifiers.new(m.name, m.type)
                b.width, b.segments, b.limit_method, b.angle_limit, b.harden_normals = m.width, m.segments, m.limit_method, m.angle_limit, m.harden_normals
            ob.matrix_world = Matrix.Translation((x, y, 0)) @ Matrix.Rotation(turn, 4, "Z") @ Matrix.Scale(k, 4)
            tile.objects.link(ob)
    hero_y = R1.y
    hero = house("hero", shelf, M, 77, 0.8, 0.95, 0.98, 0.42, "eaves", "wall0", "tile red")
    gaps = []
    for x, face, start in ((0.5, 1, 3.92), (-0.5, -1, 3.92), (-2.08, 1, 3.92), (2.28, -1, 3.92), (-2.62, -1, 3.92), (2.82, 1, 3.92), (4.7, -1, 4.0), (5.2, 1, 3.95), (-4.5, 1, 3.95), (-5.0, -1, 4.0)):
        y, last = start, -1
        while y < 13.2:
            if x == 0.5 and hero_y - 0.4 - 0.5 < y < hero_y + 0.4:
                if y < hero_y - 0.4 - 0.05:
                    y = hero_y - 0.4      # the hero's place in its row
                lay(hero, x, hero_y + 0.4, -math.pi / 2)
                y = hero_y + 0.4 + 0.004
                continue
            pick = rng.choice([i for i in range(len(kinds)) if i != last])
            last = pick
            w, parts = kinds[pick]
            if abs(x) > 2 and rng.random() < 0.13:
                gaps.append((x + 0.45 * face, y + w / 2))         # a garden and its trees
            elif not (x < -1.5 and abs(y - 10.3) < 1.0):
                # face 1: the front looks to -x
                lay(parts, x, y + w if face == 1 else y, -math.pi / 2 if face == 1 else math.pi / 2)
            y += w + 0.004
    for x0, x1 in ((-5.9, -5.0), (-4.5, -2.62), (-2.08, -0.36), (0.36, 2.28), (2.82, 4.7), (5.2, 6.1)):         # the last street, that faces the knoll
        x = x0
        while x < x1 - 0.45:
            w, parts = rng.choice(kinds)
            if x + w > x1 + 0.08:
                w, parts = kinds[2]
            lay(parts, x, 3.0, 0)
            x += w + 0.004
    for part in tower(tile, M):
        part.matrix_world = Matrix.Translation((-2.5, 10.4, 0))
    lay(house("nave", shelf, M, 78, 0.96, 1.7, 0.98, 0.8, "point", "wall0", "slate", chimney=False), -2.78, 9.92, math.pi / 2)
    # scans
    names = ["fir_tree_01", "fir_sapling_medium", "grass_medium_01", "grass_medium_02", "moss_01", "rock_moss_set_01", "rock_moss_set_02", "fern_02", "dry_branches_medium_01"]
    S = load_models(names)
    say({k: [(o.name, round(measured(o)[0], 2), len(o.data.polygons)) for o in v] for k, v in S.items()})
    way = [CAMERA(t)[0] for t in np.arange(0, LOOP, 0.05)]
    way = np.array([(p[0], (p[1] + 6) % STEP - 6, p[2]) for p in way])
    firs = S["fir_tree_01"] + S["fir_sapling_medium"]
    planted, tries = [], 0
    want = 4200
    while len(planted) < want and tries < want * 30:
        tries += 1
        x, y = rng.choice((-1, 1)) * 13 * rng.random() ** 1.5, rng.uniform(-6, STEP - 6)
        z = ground(x, y)
        in_town = 2.5 < y < 14.3 and abs(x) < 6.3
        if in_town or math.hypot(x * 0.8, y) < 2.3 or math.hypot(x - R2.x, y - R2.y) < 0.8:
            continue
        if rng.random() > 0.3 + 0.7 * min(1, z / 0.9) or float(ROUGH(x * 1.7 + 5, y)) < -1.2:
            continue
        size = rng.uniform(0.45, 0.95) * (0.75 if math.hypot(x - R2.x, y - R2.y) < 1.8 else 1)
        near = np.hypot(way[:, 0] - x, way[:, 1] - y)
        if np.any((near < 0.75) & (way[:, 2] < z + size + 0.25)):
            continue
        if any((x - a) ** 2 + (y - b) ** 2 < 0.028 for a, b in planted):
            continue
        planted.append((x, y))
        plant(rng.choice(firs), tile, x, y, z - 0.02, size, rng.uniform(0, 6.3), rng.gauss(0, 0.03))
    for x, y in gaps:
        for _ in range(3):
            plant(rng.choice(S["fir_sapling_medium"]), tile, x + rng.uniform(-0.25, 0.25), y + rng.uniform(-0.2, 0.2), -0.02, rng.uniform(0.35, 0.8), rng.uniform(0, 6.3))
    say("firs", len(planted))
    # the ground close to the lens: the phones' knoll and the hilltop
    small = [(S["moss_01"], 0.16, 0.5, "width", 90), (S["grass_medium_01"], 0.10, 0.22, "height", 130), (S["grass_medium_02"], 0.10, 0.24, "height", 110),
             (S["fern_02"], 0.12, 0.26, "height", 10), (S["dry_branches_medium_01"], 0.12, 0.3, "width", 6), (S["rock_moss_set_01"] + S["rock_moss_set_02"], 0.07, 0.3, "width", 26)]
    for cx, cy, reach, share, k in ((0.05, -0.3, 2.3, 1.0, 1.0), (R2.x, R2.y, 1.6, 0.8, 0.55)):
        for sources, lo, hi, by, count in small:
            for _ in range(int(count * share)):
                q, t = reach * math.sqrt(rng.random()), rng.uniform(0, 6.3)
                x, y, size = cx + q * math.cos(t), cy + q * math.sin(t), k * rng.uniform(lo, hi)
                if cy < 1 and abs(x - 0.05 - 0.1 * y) < 1.0 and y < 0.45:
                    size *= 0.45                   # nothing tall in front of the phone
                    if by == "height":
                        continue
                if cy > 1 and math.hypot(x - cx, y - cy) < 0.12:
                    continue
                if np.any((np.hypot(way[:, 0] - x, way[:, 1] - y) < 0.3) & (way[:, 2] < ground(x, y) + size + 0.12)):
                    continue
                plant(rng.choice(sources), tile, x, y, ground(x, y) - 0.015, size, rng.uniform(0, 6.3), 0, by)
    # the flat stone the phone leans on
    slab_rock = max(S["rock_moss_set_01"], key=lambda o: o.dimensions.x * o.dimensions.y)
    plant(slab_rock, tile, -0.5, 0.78, ground(-0.5, 0.78) - 0.1, 0.75, 0.6)
    return tile


def key(target, name, samples, index=-1, first=0):
    """Every frame of one animated value, from the frame `first`."""
    animation = target.animation_data or target.animation_data_create()
    action = animation.action or bpy.data.actions.new("a")
    animation.action = action
    curve_ = action.fcurve_ensure_for_datablock(target, name, index=max(index, 0))
    curve_.keyframe_points.add(len(samples))
    curve_.keyframe_points.foreach_set("co", np.c_[np.arange(len(samples)) + first, samples].astype(np.float32).ravel())
    for p in curve_.keyframe_points:
        p.interpolation = "LINEAR"
    curve_.update()


def pulse(t, start, rise, hold, fall):
    """0 before, 1 for a while, 0 after."""
    if t < start:
        return 0.0
    u = t - start
    if u < rise:
        return u / rise
    return 1.0 if u < rise + hold else math.exp(-(u - rise - hold) / fall)


def signals(M, scene):
    """What lights up, tile by tile."""
    root = scene.collection
    n = int(LOOP * FPS) + 2
    clock = np.arange(n) / FPS
    z1, z2 = 0.98 + 0.42 - 0.05, ground(R2.x, R2.y) - 0.02
    lean = math.radians(-13)
    for tile in (-1, 0, 1, 2):
        move, own = Matrix.Translation((0, tile * STEP, 0)), clock - tile * LOOP
        z = ground(PHONE.x, PHONE.y)
        screen = phone(root, M, move @ Matrix.Translation((PHONE.x, PHONE.y, z + 0.72)) @ Matrix.Rotation(math.radians(9), 4, "Z") @ Matrix.Rotation(lean, 4, "X"))
        z = ground(RADIO.x, RADIO.y)
        display, led, antenna = radio(root, M, move @ Matrix.Translation((RADIO.x, RADIO.y, z + 0.415)) @ Matrix.Rotation(math.radians(-14), 4, "Z") @ Matrix.Rotation(math.radians(-4), 4, "X"))
        roof, roof_tip = repeater(root, M, 0.72)
        roof.matrix_world = move @ Matrix.Translation((R1.x, R1.y, z1)) @ Matrix.Rotation(math.radians(-32), 4, "Z")
        hill, hill_tip = repeater(root, M, 0.92)
        hill.matrix_world = move @ Matrix.Translation((R2.x, R2.y, z2)) @ Matrix.Rotation(math.radians(-38), 4, "Z")
        tips = [antenna, roof.matrix_world @ roof_tip, hill.matrix_world @ hill_tip, antenna + Vector((0, STEP, 0))]
        # the message stays lit on the phone that received it, until it is sent on
        lit = lambda t: pulse(t, ARRIVE + 0.25 - LOOP, 0.22, 60, 1) if t < 0 or t < SEND else max(0.16, math.exp(-(t - SEND) / 0.5)) if t < ARRIVE else 0.0
        fresh = lambda t: pulse(t, ARRIVE + 0.25 - LOOP, 0.2, 60, 1) * (1 - 0.85 * float(ease(SEND + 0.2, SEND + 1.6, t)))
        for ob, f in ((screen, lit), (display, lambda t: max(pulse(t, SEND - 0.15, 0.1, 0.5, 0.7), pulse(t, ARRIVE - LOOP, 0.08, 0.7, 0.8))),
                      (led, lambda t: max(pulse(t, SEND - 0.1, 0.05, 0.35, 0.3), pulse(t, ARRIVE - LOOP, 0.05, 0.4, 0.5))),
                      (roof, lambda t: max(pulse(t, ROOF, 0.07, 0.35, 0.9), pulse(t, ROOF_OUT - 0.12, 0.1, 0.3, 0.7))),
                      (hill, lambda t: max(pulse(t, HILL, 0.07, 0.35, 0.9), pulse(t, HILL_OUT - 0.12, 0.1, 0.3, 0.7)))):
            ob["glow"] = 0.0
            key(ob, '["glow"]', [f(t) for t in own])
        screen["wake"] = 0.0
        key(screen, '["wake"]', [fresh(t) for t in own])
        for start, end, hop in ((SEND, ROOF, 0), (ROOF_OUT, HILL, 1), (HILL_OUT, ARRIVE, 2)):
            wave(root, M, tips[hop], tips[hop + 1], start, end, own, tile * LOOP, (-1.1, 0.0, 0.0)[hop])
        # the light an antenna throws around it when it catches the message, and when it repeats it
        for at, f, power in ((tips[0], lambda t: max(pulse(t, SEND - 0.05, 0.05, 0.12, 0.25), pulse(t, ARRIVE - LOOP, 0.05, 0.15, 0.4)), 2.2),
                             (tips[1], lambda t: max(pulse(t, ROOF, 0.05, 0.2, 0.55), pulse(t, ROOF_OUT, 0.05, 0.12, 0.3)), 2.6),
                             (tips[2], lambda t: max(pulse(t, HILL, 0.05, 0.2, 0.55), pulse(t, HILL_OUT, 0.05, 0.12, 0.3)), 3.4)):
            values = [power * f(t) for t in own]
            if max(values) > 0.001:
                bulb(root, at, 0.035, values)


def bulb(root, at, radius, values, where=None):
    data = bpy.data.lights.new("bulb", "POINT")
    data.color, data.shadow_soft_size, data.energy = YELLOW, radius, 0
    data.use_custom_distance = False
    ob = bpy.data.objects.new("bulb", data)
    ob.location = at
    ob.visible_camera = False
    root.objects.link(ob)
    key(data, "energy", values)
    if where is not None:
        for axis in range(3):
            key(ob, "location", where[:, axis], axis)


def wave(root, M, a, b, start, end, own, zero, aside=0.0):
    """One hop: a train of chirps along an arc, each a stroke that climbs across the way, as on a spectrogram.
    Each stroke is turned to the camera of the moment it is born, so it reads "/" from anywhere, like the mark of the site."""
    a, b = Vector(a), Vector(b)
    bow = 0.045 * math.hypot(b.x - a.x, b.y - a.y)
    way = [a.lerp(b, s) + Vector((aside * 4 * s * (1 - s), 0, 4 * bow * s * (1 - s))) for s in np.linspace(0, 1, 400)]
    run = np.concatenate([[0], np.cumsum([(q - p).length for p, q in zip(way, way[1:])])])
    length, pitch, half, r = float(run[-1]), 0.3, 0.105, 0.0072

    def at(s):
        i = min(int(np.searchsorted(run, s, "right")) - 1, 398)
        t = (s - run[i]) / (run[i + 1] - run[i])
        return way[i].lerp(way[i + 1], t), (way[i + 1] - way[i]).normalized()
    v, f, u = [], [], []
    s0, before = 0.06, None
    while s0 < length - 0.06:
        p, _ = at(s0)
        eye, look, _ = (Vector(c) for c in CAMERA(zero + start + (end - start) * s0 / length + 0.12))
        view = (look - eye).normalized()
        right = view.cross(Vector((0, 0, 1))).normalized()
        climb = (right * 0.8 + right.cross(view)).normalized()
        across = climb.cross(view)
        seen = (p - eye).dot(across) / max(0.3, (p - eye).dot(view))
        if before and s0 - before[0] < 1.4 and abs(seen - (before[1] - eye).dot(across) / max(0.3, (before[1] - eye).dot(view))) < 9 * r / max(0.3, (p - eye).dot(view)):
            s0 += 0.05                      # flying straight away, strokes would pile up: the next is born further
            continue
        before = (s0, p)
        fade = min(1, (s0 + 0.05) / 0.5, (length - s0) / 0.5)      # born at the antenna, gathered by the next
        rows = []
        side = climb.cross((eye - p).normalized()).normalized()
        out = side.cross(climb)
        for q in range(6):
            centre = p + climb * (half * 1.25 * fade * (2 * q / 5 - 1))
            thin = r * (0.5 if q in (0, 5) else 1)
            rows.append(len(v))
            for w in range(6):
                g = 2 * math.pi * w / 6
                v.append(centre + (side * math.cos(g) + out * math.sin(g)) * thin)
                u.append(s0 + 0.16 * q / 5)
        for p, q in zip(rows, rows[1:]):
            f += [(p + w, p + (w + 1) % 6, q + (w + 1) % 6, q + w) for w in range(6)]
        s0 += pitch
    ob = grid_mesh("wave", np.array([tuple(p) for p in v]), f, root, [M["wave"]], True, {"along": u})
    ob.visible_shadow = False
    front = lambda t: length * min(1.0, max(-0.5, (t - start) / (end - start))) + max(0.0, t - end) * length / (end - start)
    glow = lambda t: 0.0 if t < start - 0.05 or t > end + 1.6 else 1.0
    ob["front"], ob["glow"] = -1.0, 0.0
    values = [glow(t) for t in own]
    if max(values) == 0:
        bpy.data.objects.remove(ob)
        return
    key(ob, '["front"]', [front(t) - (1 if t < start else 0) for t in own])
    key(ob, '["glow"]', values)
    # the light it throws on what it flies over
    where = np.array([tuple(at(min(length, max(0.0, front(t) - 0.12)))[0]) for t in own])
    bulb(root, where[0], 0.05, [2.4 * float(ease(start, start + 0.12, t) * (1 - ease(end - 0.02, end + 0.1, t))) for t in own], where)


MOON = (math.radians(17), math.radians(15))         # its glow in the clouds: right of the way ahead, above the horizon


def cloud_grid(file, seed=4, size=0.075, wide=84.0, deep=4.5):
    """A field of clouds as a density grid, 84 x 30 units and periodic both ways: billows (Worley noise) carve what a fractal field gathers."""
    import openvdb
    from concurrent.futures import ThreadPoolExecutor
    nx, ny, nz = round(wide / size), round(STEP / size), round(deep / size)
    rng = np.random.default_rng(seed)

    def fractal(shape, steep, low):
        k = np.sqrt(sum((np.fft.fftfreq(n, 1 / n) / (n * size)).reshape([-1 if a == i else 1 for a in range(len(shape))]) ** 2 for i, n in enumerate(shape)))
        with np.errstate(divide="ignore"):
            field = np.fft.ifftn(np.fft.fftn(rng.normal(size=shape)) * np.where(k < low, 0, k ** -steep)).real
        return (field / field.std()).astype(np.float32)

    def billows(cells):
        """1 at the heart of a cell, 0 where cells meet."""
        step = STEP / cells
        n = np.array([round(wide / step), cells, max(1, round(deep / step)) + 1])
        heart = rng.random((*n, 3), dtype=np.float32)
        x, y = ((np.arange(m, dtype=np.float32) + 0.5) * size / step for m in (nx, ny))

        def layer(iz):
            z = (iz + 0.5) * size / step
            best = np.full((nx, ny), 9, np.float32)
            ix, iy = x.astype(int), y.astype(int)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        h = heart[np.ix_((ix + dx) % n[0], (iy + dy) % n[1], [(int(z) + dz) % n[2]])][:, :, 0]
                        best = np.minimum(best, (ix[:, None] + dx + h[..., 0] - x[:, None]) ** 2 + (iy[None] + dy + h[..., 1] - y[None]) ** 2 + (int(z) + dz + h[..., 2] - z) ** 2)
            return np.clip(1 - np.sqrt(best), 0, 1)
        with ThreadPoolExecutor() as pool:
            return np.stack(list(pool.map(layer, range(nz))), -1)
    cover = fractal((nx, ny), 1.9, 0.03)[:, :, None]                    # where clouds stand
    z = ((np.arange(nz) + 0.5) / nz)[None, None].astype(np.float32)
    top = np.clip(0.42 + 0.27 * cover, 0.05, 1.0)                         # the more there is, the higher it climbs
    body = np.clip(z / 0.07, 0, 1) * np.clip((top - z) / (0.35 * top), 0, 1) ** 0.6
    lumps = 0.55 * billows(14) + 0.28 * billows(31) + 0.17 * billows(67)
    wisps = fractal((nx, ny, nz), 2.4, 0.1)
    d = body * np.clip(0.36 + 0.55 * cover, 0, 1.15) + 0.07 * wisps - 1.0 + 0.95 * lumps
    d = np.clip(d / 0.4, 0, 1) * (body > 0)
    grid = openvdb.FloatGrid()
    grid.copyFromArray(d.astype(np.float32), tolerance=0.004)
    grid.transform = openvdb.createLinearTransform(voxelSize=size)
    grid.name = "density"
    openvdb.write(str(file), grids=[grid])
    say(f"clouds {nx} x {ny} x {nz}, {float((d > 0).mean()):.0%} full")


def clouds(args, scene):
    """Real volumes between the town and the far sky: they pass overhead as the camera flies, lit from the side by the last light."""
    file = Path(bpy.app.tempdir, "clouds.vdb")
    cloud_grid(file)
    n = Nodes("cloud")
    n.tree.nodes.remove(n.bsdf)
    inside = n.add("ShaderNodeAttribute", out="Factor", attribute_name="density")
    fine = n.noise(5.0, 4, 0.62)                                         # detail under the size of a cell of the grid
    thick = n.math("MULTIPLY", n.math("SUBTRACT", inside, n.math("MULTIPLY", fine, 0.38), clamp=True), args.cloud)
    far = n.add("ShaderNodeCameraData", out="View Distance")
    thick = n.math("MULTIPLY", thick, n.math("SUBTRACT", 1.0, n.ramp(far, 34.0, 74.0)))      # the haze takes the far ones
    n.tree.links.new(n.add("ShaderNodeVolumePrincipled", {"Color": (0.97, 0.975, 0.98), "Density": thick, "Anisotropy": 0.35, "Density Attribute": ""}), n.out.inputs["Volume"])
    sheet = bpy.data.collections.new("clouds")
    scene.collection.children.link(sheet)
    for k in range(-1, 4):
        volume = bpy.data.volumes.new("clouds")
        volume.filepath = str(file)
        volume.materials.append(n.material)
        ob = bpy.data.objects.new("clouds", volume)
        ob.location = (-42.0, k * STEP, 9.6)
        ob.visible_diffuse = ob.visible_glossy = False                  # the ground keeps its own light
        sheet.objects.link(ob)
    for name, energy, soft, colour, az, el in (("last light", args.lining, 4, (1.0, 0.74, 0.54), 44, 13), ("sky", args.lining * 0.5, 150, (0.55, 0.72, 1.0), 0, 80), ("town", args.lining * 0.14, 150, (1.0, 0.80, 0.66), 0, -80)):
        sun = bpy.data.lights.new(name, "SUN")
        sun.energy, sun.angle, sun.color = energy, math.radians(soft), colour
        ob = bpy.data.objects.new(name, sun)
        az, el = math.radians(az), math.radians(el)
        ob.rotation_euler = (-Vector((math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)))).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(ob)
        ob.light_linking.receiver_collection = sheet
        if el < 0:                                                      # what the ground sends back up goes through the ground
            ob.light_linking.blocker_collection = sheet
    # the lamp of the ground does not see them, neither to light them nor to be hidden by them
    apart = bpy.data.collections.new("all but clouds")
    apart.children.link(sheet)
    apart.collection_children[0].light_linking.link_state = "EXCLUDE"
    lamp = bpy.data.objects["moon"]
    lamp.light_linking.receiver_collection = lamp.light_linking.blocker_collection = apart


def air(density, sky):
    """Mist that thins with height, solved along each camera ray and laid in every material: no grain, no edge, next to no cost.
    It is lit cold by the sky and warm towards the last light, and lies in banks."""
    thick = 1.5                                      # the height over which it thins by e
    glow = Vector((math.sin(MOON[0]), math.cos(MOON[0]), math.tan(MOON[1]) * 0.4)).normalized()

    def tint(n, towards):
        """The colour of the mist, seen in the direction `towards`."""
        near = n.math("POWER", n.math("MAXIMUM", n.add("ShaderNodeVectorMath", {0: towards, 1: tuple(glow)}, 1, operation="DOT_PRODUCT"), 0.0), 7.0)
        return n.mix(near, (0.052, 0.070, 0.086), (0.250, 0.192, 0.145))
    lit = {"screen", "display", "glow", "led"}
    for m in [m for m in bpy.data.materials if m.users and m.use_nodes and m.name != "wave"]:
        n = Nodes.__new__(Nodes)
        n.material, n.tree = m, m.node_tree
        n.out = next((x for x in m.node_tree.nodes if x.type == "OUTPUT_MATERIAL" and x.is_active_output), None)
        if n.out is None or not n.out.inputs[0].links:
            continue
        before = n.out.inputs[0].links[0].from_socket
        place, back = n.add("ShaderNodeNewGeometry", out=0), n.add("ShaderNodeNewGeometry", out="Incoming")
        long, camera = n.add("ShaderNodeLightPath", out="Ray Length"), n.add("ShaderNodeLightPath")
        z1, up = n.add("ShaderNodeSeparateXYZ", {0: place}, 2), n.add("ShaderNodeSeparateXYZ", {0: back}, 2)
        z0 = n.math("MULTIPLY_ADD", up, long, z1)
        d = n.math("ADD", n.math("DIVIDE", n.math("SUBTRACT", z1, z0), thick), 0.00137)
        mean = n.math("DIVIDE", n.math("SUBTRACT", 1.0, n.math("EXPONENT", n.math("MULTIPLY", d, -1.0))), d)
        banks = n.math("MULTIPLY_ADD", n.noise(0.16, 3, 0.5, place), 1.5, 0.25)
        depth = n.math("MULTIPLY", n.math("MULTIPLY", n.math("MULTIPLY", n.math("EXPONENT", n.math("DIVIDE", z0, -thick)), mean), long), n.math("MULTIPLY", banks, density))
        share = n.math("MULTIPLY", n.math("SUBTRACT", 1.0, n.math("EXPONENT", n.math("MULTIPLY", depth, -1.0))), camera)
        # leaves cut out of a picture: no mist on what is cut away
        cut = next((x.inputs["Alpha"].links[0].from_socket for x in m.node_tree.nodes if "Alpha" in x.inputs and x.inputs["Alpha"].links), None)
        if cut:
            share = n.math("MULTIPLY", share, cut)
        towards = n.add("ShaderNodeVectorMath", {0: back, 3: -1.0}, operation="SCALE")
        mist = n.add("ShaderNodeEmission", {"Color": tint(n, towards), "Strength": 1.0})
        n.tree.links.new(n.add("ShaderNodeMixShader", {0: share, 1: before, 2: mist}), n.out.inputs[0])
        if m.name not in lit:
            m.cycles.emission_sampling = "NONE"
    # and over the sky, thicker towards the horizon
    n = Nodes.__new__(Nodes)
    n.tree = sky.id_data
    out = next(x for x in n.tree.nodes if x.type == "OUTPUT_WORLD")
    way = n.add("ShaderNodeTexCoord")
    high = n.math("MAXIMUM", n.add("ShaderNodeSeparateXYZ", {0: way}, 2), 0.012)
    eye = n.add("ShaderNodeAttribute", out=2, attribute_type="VIEW_LAYER", attribute_name="eye")
    depth = n.math("DIVIDE", n.math("MULTIPLY", n.math("EXPONENT", n.math("DIVIDE", eye, -thick)), density * thick), high)
    share = n.math("MULTIPLY", n.math("SUBTRACT", 1.0, n.math("EXPONENT", n.math("MULTIPLY", depth, -1.0))), n.add("ShaderNodeLightPath"))
    n.tree.links.new(n.add("ShaderNodeMixShader", {0: share, 1: sky.outputs[0], 2: n.add("ShaderNodeBackground", {0: tint(n, way), 1: 1.0})}), out.inputs[0])


def moon_place(im, want):
    """How to turn a sky so that its sun stands at (bearing from +y, elevation): the lamp and the picture then agree."""
    w, h = im.size
    px = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(px)
    row, col = np.unravel_index(int(np.argmax(px.reshape(h, w, 4)[..., :3].sum(-1))), (h, w))
    phi, el = ((col + 0.5) / w - 0.5) * 2 * math.pi, ((row + 0.5) / h - 0.5) * math.pi
    az = math.atan2(-math.cos(phi), math.sin(phi))       # bearing of the sun in the picture, from +y towards +x
    return (Matrix.Rotation(-az, 3, "Z") @ Matrix.Rotation(el - want[1], 3, "X") @ Matrix.Rotation(want[0], 3, "Z")).to_euler()


def build(args):
    global ASSETS
    ASSETS = Path(args.assets).resolve()
    scene = bpy.context.scene
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob)
    M = materials()
    tile = world_tile(M)
    for k in (-1, 0, 1, 2):
        ob = bpy.data.objects.new(f"tile{k}", None)
        ob.instance_type, ob.instance_collection, ob.location = "COLLECTION", tile, (0, k * STEP, 0)
        scene.collection.objects.link(ob)
    signals(M, scene)
    # night: a scanned sky, very low, and a moon that rakes the roofs from behind
    world = scene.world or bpy.data.worlds.new("night")
    scene.world = world
    world.use_nodes = True
    t = world.node_tree
    back = t.nodes["Background"]
    link = t.links.new
    sky = t.nodes.new("ShaderNodeTexEnvironment")
    sky.image = bpy.data.images.load(str(ASSETS / "skies" / "evening_road_01_puresky.exr"))
    turn, coords = t.nodes.new("ShaderNodeMapping"), t.nodes.new("ShaderNodeTexCoord")
    turn.inputs["Rotation"].default_value = moon_place(sky.image, MOON)
    link(coords.outputs["Generated"], turn.inputs[0])
    link(turn.outputs[0], sky.inputs[0])
    # the blue hour: the clouds keep their light and their depth, the last glow stands behind them
    grey, cap, deep = t.nodes.new("ShaderNodeHueSaturation"), t.nodes.new("ShaderNodeMix"), t.nodes.new("ShaderNodeGamma")
    grey.inputs["Saturation"].default_value = args.tint
    cap.data_type, cap.blend_type = "RGBA", "DARKEN"
    cap.inputs[0].default_value, cap.inputs[7].default_value = 1.0, (6.0, 6.2, 6.4, 1)
    deep.inputs[1].default_value = args.contrast
    link(sky.outputs[0], grey.inputs["Color"])
    link(grey.outputs[0], cap.inputs[6])
    link(cap.outputs[2], deep.inputs[0])
    link(deep.outputs[0], back.inputs[0])
    back.inputs[1].default_value = args.sky
    moon = bpy.data.lights.new("moon", "SUN")
    moon.energy, moon.angle, moon.color = args.moon, math.radians(1.2), (1.0, 0.83, 0.66)
    ob = bpy.data.objects.new("moon", moon)
    az, el = math.radians(52), math.radians(27)         # its light comes from further round than its glow: it draws the edges and rakes the roofs
    ob.rotation_euler = (-Vector((math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)))).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(ob)
    air(args.fog, back)
    if args.cloud:
        clouds(args, scene)
    scene["eye"] = 0.0
    key(scene, '["eye"]', [float(CAMERA(f / FPS)[0][2]) for f in range(int(LOOP * FPS) + 2)])
    # camera
    width, tall, lens = CUTS[args.cut]
    cam = bpy.data.cameras.new("camera")
    cam.sensor_fit, cam.sensor_width, cam.lens = "HORIZONTAL", 36, lens
    cam.dof.use_dof, cam.dof.aperture_blades = True, 9
    cam.clip_start = 0.01
    ob = bpy.data.objects.new("camera", cam)
    scene.collection.objects.link(ob)
    scene.camera = ob
    ob.rotation_mode = "QUATERNION"
    n = int(LOOP * FPS) + 2
    where, turn, sharp, last = [], [], [], None
    for f in range(-1, n):          # one more at each end, for the blur of the first and last images
        p, look, focus = (Vector(v) for v in CAMERA(f / FPS))
        p, look = p + hand(f / FPS, 0) * 0.006, look + hand(f / FPS, 9) * 0.0022 * (look - p).length
        aim = (look - p).to_track_quat("-Z", "Y")
        if last and aim.dot(last) < 0:
            aim.negate()
        last = aim
        where.append(p)
        turn.append(aim)
        sharp.append((focus - p).dot((look - p).normalized()))
    for axis in range(3):
        key(ob, "location", [p[axis] for p in where], axis, -1)
    for axis in range(4):
        key(ob, "rotation_quaternion", [q[axis] for q in turn], axis, -1)
    key(cam, "dof.focus_distance", sharp, first=-1)
    key(cam, "dof.aperture_fstop", [lens / 1000 / (args.soft * d) for d in sharp], first=-1)
    panel = bpy.data.lights.new("fill", "AREA")
    panel.energy, panel.size, panel.color = args.fill, 1.6, ZINC
    fill = bpy.data.objects.new("fill", panel)
    fill.parent, fill.location = ob, (-1.3, 0.9, 0.7)
    fill.rotation_euler = Vector((1.1, -0.75, -2.4)).to_track_quat("-Z", "Y").to_euler()
    fill.visible_glossy = False
    scene.collection.objects.link(fill)
    # rendering
    r, c = scene.render, scene.cycles
    r.engine = "CYCLES"
    r.resolution_x, r.resolution_y, r.resolution_percentage, r.fps = width, tall, args.scale, FPS
    r.use_motion_blur, r.motion_blur_shutter = args.blur > 0, max(args.blur, 0.01)
    r.use_persistent_data = True
    c.samples, c.use_adaptive_sampling, c.adaptive_threshold = args.samples, True, 0.02
    c.use_denoising, c.denoiser, c.denoising_input_passes, c.denoising_prefilter = True, "OPENIMAGEDENOISE", "RGB_ALBEDO_NORMAL", "ACCURATE"
    c.denoising_use_gpu = True
    c.max_bounces, c.diffuse_bounces, c.glossy_bounces, c.transparent_max_bounces, c.volume_bounces = 6 + 10 * bool(args.cloud), 2, 3, 16, 14 * bool(args.cloud)
    c.sample_clamp_indirect, c.caustics_reflective, c.caustics_refractive, c.use_light_tree = 4.0, False, False, True
    scene.view_settings.view_transform, scene.view_settings.look, scene.view_settings.exposure = "Khronos PBR Neutral", "None", args.exposure     # it keeps the brand's yellow, which AgX turns to cream
    r.image_settings.file_format, r.image_settings.color_depth = "PNG", "16"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):          # some rented machines give no OptiX
        prefs.compute_device_type = kind
        prefs.get_devices()
        cards = [d for d in prefs.devices if d.type == kind]
        if cards:
            break
    for d in prefs.devices:
        d.use = d in cards
    c.device = "GPU" if cards else "CPU"
    say("device", kind if cards else "CPU")
    # the lens: bright light spreads a little
    g = bpy.data.node_groups.new("lens", "CompositorNodeTree")
    g.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    layers, glare, out = (g.nodes.new(x) for x in ("CompositorNodeRLayers", "CompositorNodeGlare", "NodeGroupOutput"))
    for name, value in (("Type", "Bloom"), ("Quality", "High"), ("Threshold", 0.9), ("Smoothness", 0.4), ("Strength", args.bloom), ("Size", 0.55), ("Saturation", 1.0), ("Clamp", True), ("Maximum", 12.0)):
        glare.inputs[name].default_value = value
    g.links.new(layers.outputs[0], glare.inputs[0])
    g.links.new(glare.outputs[0], out.inputs[0])
    scene.compositing_node_group = g
    return scene


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--assets", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--frames", default="0")
    p.add_argument("--cut", choices=CUTS, default="wide")
    p.add_argument("--scale", type=int, default=100)
    p.add_argument("--samples", type=int, default=256)
    p.add_argument("--fog", type=float, default=0.1)
    p.add_argument("--soft", type=float, default=0.018, help="opening of the lens, as a share of the distance it is focused at")
    p.add_argument("--sky", type=float, default=0.047)
    p.add_argument("--tint", type=float, default=0.62, help="how much of its colour the sky keeps")
    p.add_argument("--cloud", type=float, default=3.2, help="how thick the clouds are; 0 leaves the far sky alone")
    p.add_argument("--lining", type=float, default=1.05, help="the last light, on them")
    p.add_argument("--fill", type=float, default=0.9, help="a dim panel beside the camera, for the faces turned from the moon")
    p.add_argument("--contrast", type=float, default=1.9)
    p.add_argument("--moon", type=float, default=7.5)
    p.add_argument("--exposure", type=float, default=0.35)
    p.add_argument("--bloom", type=float, default=0.22)
    p.add_argument("--blur", type=float, default=0.35)
    args = p.parse_args(sys.argv[sys.argv.index("--") + 1:])
    begun = time.time()
    scene = build(args)
    say(f"scene {time.time() - begun:.0f} s")
    for f in (int(x) for x in args.frames.split(",")):
        begun = time.time()
        scene.frame_set(f)
        scene.render.filepath = str(Path(args.out).resolve() / f"{f:04d}.png")
        bpy.ops.render.render(write_still=True)
        say(f"frame {f}: {time.time() - begun:.1f} s")


main()
