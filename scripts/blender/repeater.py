"""The repeater that stands on the 3D map once the reader is close (frontend/src/lib/engines/depth.js), modelled here from
nothing, with its ambient occlusion baked into the vertices. Written again, the file
holds the same triangles, though not always in the same order:

    blender --background --factory-startup --python scripts/blender/repeater.py -- meshinsight/web/vendor/repeater-1.bin

A solar repeater as people build them: a galvanised mast on a plate, a panel facing south, a box, a fibreglass antenna.
Metres; x is east, y is north, z is up. On the map the mast grows with the traffic: what is above CUT moves up as it is,
and only the shaft that crosses CUT stretches.
A repeater scanned by its owner keeps the bare mast alone: depth.js (readRepeater) finds it as what is under CUT, the STATE band, and
the ZINC within SHAFT of the axis, so nothing else of ZINC may come that close.

The file, deflated (zlib), little endian:
    8 bytes    "BMLREP" and the version, 1, as uint16
    uint16 x 2 vertices, triangles
    float32 x 6 half the size of the quantised cube (m); height, half-width of the equipment; x, y, z of the antenna's tip
    vertices   16 bytes each: int16 x 4  position over the cube, then 1 above CUT, 0 under it
                              int8 x 4   normal, then 0
                              uint8 x 4  ambient light left (0 dark, 255 open), material (MATERIALS), u, v (solar panel only)
    triangles  uint16 x 3, counter-clockwise from outside
A changed model takes the next number in its name (render.py: MAP_ASSETS): the file is cached for a year."""
import math
import struct
import sys
import zlib
from pathlib import Path

import bmesh
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

MATERIALS = ZINC, PAINT, GLASS, FIBRE, BLACK, ALU, STATE = range(7)      # depth.js: RIGGED shades them by number (INK, GLOSS)
CUT = 0.31
SPREAD = 0.45            # the shaft of an ordinary repeater, for the light that reaches each part
RAYS, REACH = 384, 0.7
SMOOTH = math.cos(math.radians(50))
LIMIT_TRIANGLES, LIMIT_BYTES = 1500, 60_000

corners = []             # triangles: ([Vector] * 3, material, [uv] * 3)


def add(points, faces, material, place=Matrix(), uv=None):
    points = [place @ Vector(p) for p in points]
    for face in faces:
        for k in range(1, len(face) - 1):
            tri = (face[0], face[k], face[k + 1])
            corners.append(([points[i] for i in tri], material, [uv[i] if uv else (0, 0) for i in tri]))


def box(centre, size, bevel, material, segments=1, turn=Matrix()):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1)
    bmesh.ops.scale(bm, vec=size, verts=bm.verts)
    if bevel:
        bmesh.ops.bevel(bm, geom=bm.edges[:], offset=bevel, segments=segments, profile=0.5, affect="EDGES", clamp_overlap=True)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.index_update()
    add([v.co.copy() for v in bm.verts], [[v.index for v in f.verts] for f in bm.faces], material, Matrix.Translation(centre) @ turn)
    bm.free()


def lathe(foot, profile, sides, material, turn=Matrix(), phase=0.5):
    """A turned part: (radius, height) from the bottom up; a radius of 0 closes it."""
    points, rings, faces = [], [], []
    for r, z in profile:
        ring = [len(points) + k for k in range(sides if r else 1)]
        points += [(r * math.cos((k + phase) / sides * math.tau), r * math.sin((k + phase) / sides * math.tau), z) for k in range(len(ring))]
        rings.append(ring)
    for a, b in zip(rings, rings[1:]):
        for k in range(sides):
            j = (k + 1) % sides
            faces.append([a[k], a[j], b[0]] if len(b) == 1 else [a[0], b[j], b[k]] if len(a) == 1 else [a[k], a[j], b[j], b[k]])
    add(points, faces, material, Matrix.Translation(foot) @ turn)


def cable(knots, radius, sides, steps, material):
    """A tube along a Catmull-Rom curve through the knots, open where it enters something."""
    knots = [Vector(k) for k in knots]
    line = [knots[0] * 2 - knots[1], *knots, knots[-1] * 2 - knots[-2]]
    path = []
    for i in range(1, len(line) - 2):
        a, b, c, d = line[i - 1:i + 3]
        for t in (k / steps for k in range(steps)):
            path.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t + (3 * b - a - 3 * c + d) * t ** 3))
    path.append(knots[-1])
    points, faces, side = [], [], Vector((0.3, 1, 0))
    for i, p in enumerate(path):
        ahead = (path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]).normalized()
        side = (side - ahead * side.dot(ahead)).normalized()
        up = ahead.cross(side)
        points += [p + radius * (math.cos(k / sides * math.tau) * side + math.sin(k / sides * math.tau) * up) for k in range(sides)]
    for i in range(len(path) - 1):
        for k in range(sides):
            j = (k + 1) % sides
            faces.append([i * sides + k, i * sides + j, (i + 1) * sides + j, (i + 1) * sides + k])
    add(points, faces, material)


def model():
    mast, sides = 0.03, 12
    # the foot: a plate, its bolts, a socket and four gussets that hold it upright
    box((0, 0, 0.012), (0.42, 0.42, 0.024), 0, ZINC)
    for x in (-0.165, 0.165):
        for y in (-0.165, 0.165):
            lathe((x, y, 0.024), [(0.02, 0), (0.02, 0.02), (0, 0.024)], 6, ZINC)
    lathe((0, 0, 0.024), [(0.041, 0), (0.041, 0.14), (0.036, 0.148), (mast, 0.148)], sides, ZINC)
    for k in range(4):
        profile = [(0.036, 0.024), (0.175, 0.024), (0.175, 0.045), (0.05, 0.21), (0.036, 0.21)]
        n = len(profile)
        add([(r, side, z) for side in (-0.006, 0.006) for r, z in profile],
            [list(range(n)), list(range(2 * n - 1, n - 1, -1)), *([(i + 1) % n, i, i + n, (i + 1) % n + n] for i in range(1, n - 1))], ZINC, Matrix.Rotation(k * math.pi / 2, 4, "Z"))
    # the shaft; the ring of vertices on each side of CUT lets it stretch
    lathe((0, 0, 0), [(mast, 0.15), (mast, CUT - 0.01), (mast, CUT + 0.01), (mast, 0.72), (mast, 1.02), (mast, 1.3), (mast, 1.6)], sides, ZINC)
    lathe((0, 0, 1.6), [(0.034, -0.03), (0.034, 0.004), (0, 0.016)], sides, ZINC)
    # the solar panel, on two arms clamped to the mast
    lean = math.radians(52)
    turn, middle, w, h = Matrix.Rotation(lean, 4, "X"), Vector((0, -0.2, 0.66)), 0.45, 0.32
    place = Matrix.Translation(middle) @ turn
    a, b, rim = w / 2, h / 2, 0.016
    outer, inner = [(-a, -b), (a, -b), (a, b), (-a, b)], [(-a + rim, -b + rim), (a - rim, -b + rim), (a - rim, b - rim), (-a + rim, b - rim)]
    around = lambda i, j, step=4: [[i + k, i + (k + 1) % step, j + (k + 1) % step, j + k] for k in range(step)]      # noqa: E731
    chamfer = [(x * (1 - 0.004 / a), y * (1 - 0.004 / b)) for x, y in outer]
    add([(*p, -0.016) for p in outer] + [(*p, 0.012) for p in outer] + [(*p, 0.016) for p in chamfer] + [(*p, 0.016) for p in inner] + [(*p, 0.008) for p in inner],
        [[3, 2, 1, 0], *around(0, 4), *around(4, 8), *around(8, 12), *around(12, 16)], ALU, place)
    add([(*p, 0.008) for p in inner], [[0, 1, 2, 3]], GLASS, place, [(0, 0), (1, 0), (1, 1), (0, 1)])
    box(place @ Vector((0, 0.06, -0.027)), (0.11, 0.07, 0.022), 0, BLACK, turn=turn)
    for x in (-0.075, 0.075):
        box((x, -0.125, 0.575), (0.022, 0.25, 0.03), 0, ALU)
        box((x, -0.06, 0.765), (0.022, 0.1, 0.03), 0, ALU)
    for z in (0.575, 0.765):
        box((0, 0, z), (0.185, 0.085, 0.036), 0, ZINC)
    # the weatherproof box: body, gasket, lid, hinges, latches, glands, and the clamps that hold it
    front = -0.045
    box((0, front - 0.058, 1.14), (0.24, 0.116, 0.32), 0.012, PAINT)
    box((0, front - 0.12, 1.14), (0.226, 0.014, 0.306), 0, BLACK)
    box((0, front - 0.141, 1.14), (0.25, 0.034, 0.33), 0.012, PAINT, 2)
    for z in (1.05, 1.23):
        lathe((-0.129, front - 0.122, z - 0.025), [(0.011, 0), (0.011, 0.05), (0, 0.05)], 6, ZINC)
        box((0.127, front - 0.128, z), (0.012, 0.044, 0.034), 0, BLACK)
        box((0, 0, z), (0.15, 0.09, 0.034), 0, ZINC)
    glands = [Vector((x, front - 0.058, 0.98)) for x in (-0.065, 0, 0.065)]
    for g in glands:
        lathe(g, [(0, -0.034), (0.014, -0.03), (0.021, -0.014), (0.021, 0.004)], 6, BLACK)
    # the band that carries the state, and nothing else does: all around the mast, over the box, seen from every side
    lathe((0, 0, 1.33), [(mast, 0), (0.052, 0.01), (0.052, 0.13), (mast, 0.14)], sides, STATE)
    # the antenna beside the top of the mast: connector, ferrule, fibreglass
    x = 0.078
    lathe((x, 0, 1.4), [(0.009, 0), (0.013, 0.004), (0.013, 0.032), (0.017, 0.034), (0.017, 0.056), (0.012, 0.058)], 8, ZINC)
    lathe((x, 0, 1.456), [(0.012, 0), (0.021, 0.003), (0.021, 0.15), (0.0165, 0.16)], 10, ALU)
    lathe((x, 0, 1.6), [(0.0165, 0), (0.0165, 0.3), (0.0155, 0.64), (0.0145, 0.68), (0.008, 0.694), (0, 0.697)], 10, FIBRE)
    for z in (1.5, 1.565):
        box((x / 2, 0, z), (0.155, 0.075, 0.022), 0.005, ZINC)
    # the coax, with its drip loop, and the panel's lead
    cable([glands[2] + Vector((0, 0, -0.03)), (0.08, -0.09, 0.9), (0.135, -0.04, 0.91), (0.155, -0.01, 1.03), (0.145, 0, 1.22), (0.095, 0, 1.32), (x, 0, 1.4)], 0.0075, 4, 3, BLACK)
    cable([glands[0] + Vector((0, 0, -0.03)), (-0.07, -0.09, 0.88), (-0.05, -0.1, 0.78), place @ Vector((-0.03, 0.06, -0.03))], 0.007, 4, 3, BLACK)
    return Vector((x, 0, 2.297))


def baked(tris):
    """The light left at each corner: rays over its hemisphere, a hit weighing less the further it is."""
    lift = [[p + Vector((0, 0, SPREAD if p.z > CUT else 0)) for p in points] for points, _, _ in tris]
    points = [p for t in lift for p in t] + [Vector(p) for p in ((-9, -9, 0), (9, -9, 0), (9, 9, 0), (-9, 9, 0))]
    n = len(points) - 4
    tree = BVHTree.FromPolygons(points, [(i, i + 1, i + 2) for i in range(0, n, 3)] + [(n, n + 1, n + 2, n + 3)])
    spiral = [(math.sqrt((i + 0.5) / RAYS), i * math.pi * (3 - math.sqrt(5))) for i in range(RAYS)]      # as many rays as the cosine asks
    seen = {}

    def light(p, normal, centre):
        key = (tuple(round(c, 5) for c in p), tuple(round(c, 2) for c in normal), tuple(round(c, 5) for c in centre))
        if key not in seen:
            side = normal.orthogonal().normalized()
            up, start, shade = normal.cross(side), p.lerp(centre, 0.04) + normal * 0.0015, 0
            for r, angle in spiral:
                hit = tree.ray_cast(start, side * (r * math.cos(angle)) + up * (r * math.sin(angle)) + normal * math.sqrt(1 - r * r), REACH)
                if hit[0] is not None:
                    shade += (1 - hit[3] / REACH) ** 1.5
            seen[key] = 1 - shade / RAYS
        return seen[key]
    return lambda i, k, normal: light(lift[i][k], normal, sum(lift[i], Vector()) / 3)


def main():
    out = Path(sys.argv[sys.argv.index("--") + 1])
    tip = model()
    tris = [t for t in corners if (t[0][1] - t[0][0]).cross(t[0][2] - t[0][0]).length > 1e-9]
    faces = [(p[1] - p[0]).cross(p[2] - p[0]) for p, _, _ in tris]      # as long as the face is large: what a corner weighs its faces with
    near = {}
    for i, (points, material, _) in enumerate(tris):
        for p in points:
            near.setdefault((material, *(round(c, 5) for c in p)), []).append(faces[i])
    light, size = baked(tris), max(abs(c) for points, _, _ in tris for p in points for c in p)
    vertices, order, sums = {}, [], {}
    for i, (points, material, uvs) in enumerate(tris):
        for k, (p, uv) in enumerate(zip(points, uvs)):
            own = faces[i].normalized()
            normal = sum((f for f in near[(material, *(round(c, 5) for c in p))] if f.normalized().dot(own) > SMOOTH), Vector()).normalized()
            key = (*(round(c / size * 32767) for c in p), int(p.z > CUT), *(round(c * 127) for c in normal), 0, material, *(round(c * 255) for c in uv))
            order.append(vertices.setdefault(key, len(vertices)))
            sums.setdefault(key, []).append(light(i, k, normal))      # the triangles that share a corner share its light
    half = max(abs(p.x) for points, _, _ in tris for p in points if p.z > CUT)
    data = b"BMLREP" + struct.pack("<HHH6f", 1, len(vertices), len(tris), size, tip.z, half, *tip)
    data += b"".join(struct.pack("<4h4b4B", *key[:8], round(255 * sum(sums[key]) / len(sums[key])), *key[8:]) for key in vertices)
    data += struct.pack(f"<{len(order)}H", *order)
    packed = zlib.compress(data, 9)
    print(f"{len(tris)} triangles, {len(vertices)} vertices, {len(data)} bytes, {len(packed)} deflated")
    assert len(tris) <= LIMIT_TRIANGLES and len(packed) <= LIMIT_BYTES
    out.write_bytes(packed)


main()
