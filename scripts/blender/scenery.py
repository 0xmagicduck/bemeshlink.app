"""The small things that make the 3D map a landscape (frontend/src/lib/engines/living.js): trees, houses, landmarks, aircraft
and clouds, modelled here from nothing like the pieces of a hand-made diorama, with their ambient occlusion baked into the vertices.
Written again, the file holds the same shapes, though not always in the same order:

    blender --background --factory-startup --python scripts/blender/scenery.py -- meshinsight/web/vendor/scenery-1.bin

Metres; x is east, y is north, z is up. The origin is the centre of the foot; aircraft and clouds have theirs in their middle, and an
aircraft flies north. A cloud has no unit: it is about 2 wide. The walls of HOUSES stand exactly on a box, so that they stretch to a
real footprint: only the roof (0.45 m), the cornices (0.35 m) and the panes (0.12 m at most) stick out of it.
Faces nobody sees are left out: under a building, under the branches of a fir, under a roof that juts out.
The map lights these colours by up to 1.6 (squared): a white is written as a light grey here, or it would lose its shading.

The file, deflated (zlib), little endian:
    header     12 bytes: "BMLSCN", the version, 1, as uint16; uint16 models; uint16 0
    models     48 bytes each: 12 ASCII bytes  name, padded with zeros
                              uint16 x 2      vertices, triangles
                              float32 x 4     half the size of the quantised cube; height of the top; half extents on x and y, of the
                                              walls for HOUSES, of everything for the others
                              float32 x 3     centre of the ROTOR, zeros without one
                              uint32          the axis it turns around: 0 none, 1 x, 2 y, 3 z
    vertices   model after model, 16 bytes each: int16 x 3  position over the cube, then uint16  part (PARTS)
                                                 int8 x 4   normal, then 0
                                                 uint8 x 4  colour (sRGB), ambient light left (0 dark, 255 open)
    triangles  model after model, uint16 x 3, counter-clockwise from outside, counted from the model's first vertex
A changed model takes the next number in the file's name (render.py: MAP_ASSETS): it is cached for a year."""
import math
import random
import struct
import sys
import zlib
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector, noise
from mathutils.bvhtree import BVHTree

PARTS = STILL, LEAF, NEEDLE, WINDOW, ROTOR, WALL, ROOF, RED, GREEN, STROBE, BEACON = range(11)
HOUSES = "house", "row", "farm", "tower"
FLYING = "airliner", "prop", "heli", "cloud1", "cloud2", "cloud3"      # no ground under them to darken their belly
RAYS = 256
LIMIT_BYTES = 220_000
WHITE, GLASS, STONE = "cfcabf", "53626d", "a39d92"      # joinery, panes, sills and plinths

pieces = []              # of the model being made: triangles, ([Vector] * 3, [normal or None] * 3, part, [colour] * 3, crease, piece, shades)


def ink(colour, p, centre):
    """A colour is "rrggbb", or a function of the corner and of the middle of its triangle that gives one."""
    if callable(colour):
        colour = colour(p, centre)
    return tuple(bytes.fromhex(colour))


def blend(a, b, t):
    return "".join(f"{round(x + (y - x) * min(1, max(0, t))):02x}" for x, y in zip(bytes.fromhex(a), bytes.fromhex(b)))


def mottled(low, high, bottom, top, grain, patches=0.7):
    """Leaves: lighter towards the top, with soft patches of light and shade as large as the grain."""
    return lambda p, c: blend(low, high, 0.75 * (p.z - bottom) / (top - bottom) + 0.12 + patches * noise.noise(p / grain))


def add(points, faces, part, colour, place=Matrix(), crease=40, normals=None, solid=False, shades=True):
    """One piece: its corners are smoothed together where its faces turn by less than the crease (degrees). A solid piece is turned
    inside out if it needs to be, so that its maker need not think about the order of its corners. A trim shades nothing: it would
    blacken the corners it covers, and with them the whole wall."""
    points, tris = [place @ Vector(p) for p in points], [(f[0], f[k], f[k + 1]) for f in faces for k in range(1, len(f) - 1)]
    if solid:
        middle = sum(points, Vector()) / len(points)
        if sum((points[a] - middle).dot((points[b] - points[a]).cross(points[c] - points[a])) for a, b, c in tris) < 0:
            tris = [(a, c, b) for a, b, c in tris]
    number = len(pieces)
    for t in tris:
        corners = [points[i] for i in t]
        if (corners[1] - corners[0]).cross(corners[2] - corners[0]).length > 1e-7:
            centre = sum(corners, Vector()) / 3
            pieces.append((corners, [normals[i] if normals else None for i in t], part, [ink(colour, p, centre) for p in corners], crease, number, shades))


def box(foot, size, part, colour, sides="NSEWT", top=1, turn=Matrix(), shades=True):
    """A box on its foot, open where nobody looks; its top can be narrower."""
    x, y, z = size[0] / 2, size[1] / 2, size[2]
    points = [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0), (-x * top, -y * top, z), (x * top, -y * top, z), (x * top, y * top, z), (-x * top, y * top, z)]
    faces = {"S": (0, 1, 5, 4), "E": (1, 2, 6, 5), "N": (2, 3, 7, 6), "W": (3, 0, 4, 7), "T": (4, 5, 6, 7), "B": (3, 2, 1, 0)}
    add(points, [faces[s] for s in sides], part, colour, Matrix.Translation(foot) @ turn, shades=shades)


def loft(rings, part, colour, place=Matrix(), crease=75, ends=(0, 0), shades=True):
    """A skin over rings of as many points each, closed at the ends that ask for it."""
    n = len(rings[0])
    faces = [(i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k) for i in range(len(rings) - 1) for k in range(n)]
    if ends[0]:
        faces.append(tuple(range(n))[::-1])
    if ends[1]:
        faces.append(tuple(range((len(rings) - 1) * n, len(rings) * n)))
    add([p for ring in rings for p in ring], faces, part, colour, place, crease, solid=True, shades=shades)


def lathe(foot, profile, sides, part, colour, place=Matrix(), crease=75, phase=0.5, ends=(0, 0), shades=True):
    """A turned part: (radius, height) from the bottom up; a radius of 0 closes it."""
    turns = [(k + phase) / sides * math.tau for k in range(sides)]
    loft([[(r * math.cos(t), r * math.sin(t), z) for t in turns] for r, z in profile], part, colour, Matrix.Translation(foot) @ place, crease, ends, shades)


def beam(a, b, thick, part, colour, sides=3, thin=None, ends=(0, 0)):
    """A bar from a to b, as thick at a as at b unless told otherwise."""
    a, b = Vector(a), Vector(b)
    lathe(a, [(thick, 0), (thin or thick, (b - a).length)], sides, part, colour, (b - a).to_track_quat("Z", "Y").to_matrix().to_4x4(), 75 if sides != 4 else 40, ends=ends)


def ball(centre, radii, count, part, colour, crease=80):
    """A round thing of 2 * count - 4 triangles: points that push each other away on a sphere."""
    points = [Vector((math.sqrt(1 - z * z) * math.cos(a), math.sqrt(1 - z * z) * math.sin(a), z)) for z, a in ((1 - (2 * i + 1) / count, i * math.pi * (3 - math.sqrt(5))) for i in range(count))]
    for _ in range(60 if count > 30 else 200):
        points = [(p + 0.05 * sum(((p - q) / (p - q).length ** 3 for q in points if q is not p), Vector())).normalized() for p in points]
    bm = bmesh.new()
    for p in points:
        bm.verts.new(p)
    bmesh.ops.convex_hull(bm, input=bm.verts)
    bm.verts.index_update()
    bmesh.ops.triangulate(bm, faces=bm.faces)
    swell = 1.05 if count < 30 else 1.01         # a sphere of flat faces looks smaller than the one it stands for
    add([[c + r * swell * v for c, r, v in zip(centre, radii, p.co)] for p in bm.verts], [[v.index for v in f.verts] for f in bm.faces], part, colour, crease=crease,
        normals=[Vector(v / r for v, r in zip(p.co, radii)).normalized() for p in bm.verts], solid=True)
    bm.free()


def puff(balls, triangles, part, colour, melt, flat=None, bend=0.0, blur=1.0, sunk=False, even=6):
    """The skin of balls (x, y, z, radius) melted together, with nothing inside, and flat under a height (sunk: its base left out).
    Its normals are those of the true shape, which so few triangles would not give, melted `blur` times more, then bent towards
    those of one round thing around it all: light rolls over a crown instead of breaking on every lobe."""
    centres, radii = np.array([b[:3] for b in balls]), np.array([b[3] for b in balls])

    def field(p, melt):
        d = -melt * np.logaddexp.reduce((radii - np.linalg.norm(p[:, None] - centres, axis=2)) / melt, axis=1)
        return d if flat is None else melt * 0.6 * (np.logaddexp(d / melt / 0.6, (flat - p[:, 2]) / melt / 0.6) - 0.3)      # a rounded edge above the base

    def slope(p, melt, e=1e-3):
        return np.stack([field(p + e * a, melt) - field(p - e * a, melt) for a in np.eye(3)], axis=1) / (2 * e)

    def drawn(p, times):
        for _ in range(times):
            g = slope(p, melt)
            p = p - g * (field(p, melt) / np.maximum((g * g).sum(axis=1), 0.1))[:, None]
        return p

    bm = bmesh.new()
    for x, y, z, r in balls:
        bmesh.ops.create_icosphere(bm, subdivisions=3, radius=r + melt * 0.3, matrix=Matrix.Translation((x, y, z)))
    mesh = bpy.data.meshes.new("puff")
    bm.to_mesh(mesh)
    bm.free()
    thing = bpy.data.objects.new("puff", mesh)
    bpy.context.collection.objects.link(thing)
    remesh = thing.modifiers.new("skin", "REMESH")
    remesh.mode, remesh.voxel_size = "VOXEL", max(radii) / 9

    def settled():
        done = bpy.data.meshes.new_from_object(thing.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        thing.modifiers.clear()
        thing.data = done
        return done
    skin = settled()
    skin.vertices.foreach_set("co", drawn(np.array([v.co for v in skin.vertices]), 8).ravel())
    skin.calc_loop_triangles()
    fewer = thing.modifiers.new("fewer", "DECIMATE")
    fewer.ratio, fewer.use_collapse_triangulate = triangles / len(skin.loop_triangles), True
    skin = settled()
    points, faces, beside = np.array([v.co for v in skin.vertices]), [tuple(p.vertices) for p in skin.polygons], {}
    for a, b, c in faces:
        for v, others in ((a, (b, c)), (b, (a, c)), (c, (a, b))):
            beside.setdefault(v, set()).update(others)
    for _ in range(even):        # triangles of much the same size, whose edges cut no lobe; too much of it folds thin limbs
        points = drawn(points + 0.4 * (np.array([points[list(beside[i])].mean(axis=0) for i in range(len(points))]) - points), 2)
    bpy.data.objects.remove(thing)
    low, high = points.min(axis=0), points.max(axis=0)
    true, whole = slope(points, melt * blur), (points - (low + high) / 2) / ((high - low) / 2) ** 2
    normals = [((1 - bend) * Vector(a).normalized() + bend * Vector(b).normalized()).normalized() for a, b in zip(true, whole)]
    if sunk:
        faces = [f for f in faces if max(points[i][2] for i in f) > flat + melt * 0.35]
    add([Vector(p) for p in points], faces, part, colour, normals=normals)


# ---- buildings

def side(way, far, shift=0.0):
    """The plane of a wall that looks S, N, E or W, far from the origin: x to the right along it, y up, z out."""
    u, out = {"S": ((1, 0, 0), (0, -1, 0)), "N": ((-1, 0, 0), (0, 1, 0)), "E": ((0, 1, 0), (1, 0, 0)), "W": ((0, -1, 0), (-1, 0, 0))}[way]
    m = Matrix((u, (0, 0, 1), out)).transposed().to_4x4()
    m.translation = Vector(out) * far + Vector(u) * shift
    return m


def pane(wall, u, z, w, h, colour, part=STILL, lift=0.12, peak=0.0, arch=0):
    """A flat thing on a wall: window, door, band; with a peak, its head is pointed, or a Gothic arch of as many steps a side."""
    a = w / 2
    turns = [k / (arch + 1) * math.pi / 3 for k in range(arch, 0, -1)]
    right = [(u + a * (2 * math.cos(t) - 1), z + h + peak * math.sin(t) / math.sin(math.pi / 3)) for t in turns]
    head = [*right[::-1], (u, z + h + peak), *((2 * u - x, y) for x, y in right)] if peak else []
    points = [(u - a, z), (u + a, z), (u + a, z + h), *head, (u - a, z + h)]
    add([(*p, lift) for p in points], [tuple(range(len(points)))], part, colour, wall)


def disc(wall, u, z, r, sides, colour, lift=0.12):
    add([(u + r * math.cos(k / sides * math.tau), z + r * math.sin(k / sides * math.tau), lift) for k in range(sides)], [tuple(range(sides))], STILL, colour, wall)


def window(wall, u, z, w, h, frame=WHITE, rim=0.11, glass=GLASS, leaves=1, sill=STONE):
    """A frame, its panes, and the sill under it."""
    pane(wall, u, z - rim, w + 2 * rim, h + 2 * rim, frame, lift=0.06)
    wide = (w - (leaves - 1) * 0.12) / leaves
    for k in range(leaves):
        pane(wall, u + (k - (leaves - 1) / 2) * (wide + 0.12), z, wide, h, glass, WINDOW)
    if sill:
        pane(wall, u, z - rim - 0.14, w + 0.5, 0.14, sill, lift=0.1)


def plinth(wall, *spans, tall=0.5, colour=STONE):
    for a, b in spans:
        pane(wall, (a + b) / 2, 0, b - a, tall, colour, lift=0.05)


def walls(x, y, eaves, ridge, colour, place=Matrix(), sides="SNEW", part=WALL, foot=1.3):
    """Four walls under a gable whose ridge runs along x, cut at the foot: the shade of the ground stays near it."""
    points = [(sx * x, sy * y, z) for z in (0, foot, eaves) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))] + [(-x, 0, ridge), (x, 0, ridge)]
    faces = {"S": ((0, 1, 5, 4), (4, 5, 9, 8)), "N": ((2, 3, 7, 6), (6, 7, 11, 10)), "E": ((1, 2, 6, 5), (5, 6, 10, 13, 9)), "W": ((3, 0, 4, 7), (7, 4, 8, 12, 11))}
    add(points, [f for s in sides for f in faces[s]], part, colour, place)


def roof(x, y, eaves, ridge, colour, place=Matrix(), over=0.45, thick=0.16, gables=0.3, part=ROOF, ends="EW", valley=0.0, trim=None, cap=None):
    """The two slopes over those walls, as thin as tiles on their battens, with an edge of the colour of the trim and a line of ridge
    tiles for a cap; the ridge runs on by the valley, into another roof."""
    fall = (ridge - eaves) / y
    low, west, east = eaves - over * fall, -x - gables, x + gables * (not valley)
    points = [(e + (valley if e > 0 and not p[0] else 0), *p) for e in (west, east) for p in ((-y - over, low), (-y - over, low + thick), (0, ridge + thick), (y + over, low + thick), (y + over, low), (0, ridge))]
    add(points, [(1, 7, 8, 2), (2, 8, 9, 3)], part, lambda p, c: blend(blend(colour, "3c3c3c", 0.12), blend(colour, "ffffff", 0.07), (p.z - low) / (ridge - low)) if part == ROOF else colour, place)
    add(points, [(0, 6, 7, 1), (3, 9, 10, 4)] + [(0, 1, 2, 5), (5, 2, 3, 4)] * ("W" in ends) + [(6, 11, 8, 7), (11, 10, 9, 8)] * ("E" in ends), part, trim or blend(colour, "3c3c3c", 0.25), place)
    if cap:
        half = 0.24
        add([(e, s * half, ridge + thick + (0.1 if not s else 0.03 - half * fall)) for e in (west - 0.02, east + 0.02 + valley) for s in (-1, 0, 1)], [(0, 3, 4, 1), (1, 4, 5, 2)], part, cap, place, shades=False)


def dormer(wall, u, z, w, h, rise, back, colour, slates, leaves=2):
    """A small gable in the slope over that wall, whose face stands on the plane of the wall."""
    a, half = w / 2, (back + 0.18) / 2
    add([(u - a, z, 0), (u + a, z, 0), (u + a, z + h, 0), (u, z + h + rise, 0), (u - a, z + h, 0), (u - a, z, -back), (u - a, z + h, -back), (u + a, z, -back), (u + a, z + h, -back)],
        [(0, 1, 2, 3, 4), (5, 0, 4, 6), (1, 7, 8, 2)], STILL, colour, wall, shades=False)
    roof(half, a, z + h, z + h + rise, slates, wall @ Matrix(((0, 1, 0, u), (0, 0, 1, 0), (1, 0, 0, 0.18 - half), (0, 0, 0, 1))), over=0.14, thick=0.1, gables=0, ends="E", trim=WHITE)
    window(wall, u, z + 0.2, w - 0.4, h - 0.3, leaves=leaves, sill=None, rim=0.1)


def chimney(x, y, z, wide, deep, tall, brick="8a6656", pale="a99a88"):
    """A stack, the band that crowns it and the dark of its flues."""
    box((x, y, z), (wide, deep, tall - 0.2), STILL, brick, sides="NSEW")
    box((x, y, z + tall - 0.2), (wide + 0.16, deep + 0.16, 0.2), STILL, pale)
    add([(x + sx * (wide / 2 - 0.12), y + sy * (deep / 2 - 0.12), z + tall + 0.02) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))], [(0, 1, 2, 3)], STILL, "5b524c")


def house():
    tiles, x, y = "88675c", 5, 4
    walls(x, y, 5, 8.2, "a58b7c")
    roof(x, y, 5, 8.2, tiles, trim="b9b0a4", cap="957166")
    chimney(2.9, 1.2, 6.5, 0.95, 0.75, 3.4)
    south, north, east, west = side("S", y), side("N", y), side("E", x), side("W", x)
    for wall in (east, west):
        plinth(wall, (-y, y))
    plinth(south, (-x, -0.85), (0.85, x))
    plinth(north, (-x, x))
    for u in (-2.95, 2.95):
        window(south, u, 0.95, 2, 1.4, leaves=2)
        window(south, u, 3.15, 1.5, 1.15, leaves=2)
    pane(south, 0, 0, 1.5, 2.5, WHITE, lift=0.06)
    pane(south, 0, 0, 1.15, 2.05, "5c7064")
    pane(south, 0, 2.12, 1.15, 0.26, GLASS, WINDOW)
    dormer(side("S", 3.4), 0, 5.55, 1.9, 1.3, 0.75, 2.5, "bdb6aa", tiles)
    window(north, -2.2, 0.75, 2.6, 1.6, leaves=2)
    window(north, 2.7, 0.95, 1.2, 1.3, sill=None)
    for u in (-2.4, 2.4):
        window(north, u, 3.2, 1.2, 1.1, sill=None)
    window(east, 0, 5.1, 1, 1.2, leaves=1)
    window(west, 0, 5.1, 1, 1.2, leaves=1)
    window(east, -1.8, 0.95, 1.1, 1.4)


def row():
    plaster, slate, white, x, y = "b5a593", "6d6c6b", "cbc6ba", 3, 5.5
    walls(x, y, 8.8, 11, plaster)
    roof(x, y, 8.8, 11, slate, gables=0, over=0.3, thick=0.14, cap="787775")
    for way in "SN":
        front = side(way, y)
        plinth(front, (-x, 0.85), (2.35, x), tall=0.6, colour="7f8287")
        window(front, -1.1, 1.05, 1.8, 1.8, white, leaves=2)
        for u in (-1.35, 1.35):
            window(front, u, 4.05, 1.15, 2, white)
            window(front, u, 6.75, 1.1, 1.35, white, sill=None)
        pane(front, 0, 3.4, 2 * x, 0.16, "c4b9a6", lift=0.06)
        pane(front, 1.6, 0, 1.4, 3, white, lift=0.06)
        pane(front, 1.6, 0, 1.0, 2.15, "7b5850" if way == "S" else "5f6d66")
        pane(front, 1.6, 2.25, 1.0, 0.55, GLASS, WINDOW)
        box(front @ Vector((0, 8.35, 0.16)), (2 * x, 0.32, 0.4), STILL, white, sides="ST" if way == "S" else "NT")
    chimney(-2.35, 1.6, 9.6, 0.75, 1.5, 2.1)
    dormer(side("S", 4.2), 0.35, 9.4, 1.7, 1.05, 0.5, 2.6, white, slate)


def farm():
    white, tar, tiles, green, frame = "b9b1a3", "6b645e", "87665b", "66786c", "c9c3b7"
    # the dwelling, long and low, from x = -11 to 3.5; the barn across the end of it
    a, y, west, barn = 7.25, 4.5, Matrix.Translation((-3.75, 0, 0)), Matrix.Translation((7.25, 0, 0)) @ Matrix.Rotation(math.pi / 2, 4, "Z")
    walls(a, y, 3.1, 6.6, white, west, "SNW", foot=1)
    roof(a, y, 3.1, 6.6, tiles, west, valley=2.4, cap="937064")
    walls(y, 3.75, 4.4, 8.4, white, barn, foot=1)
    roof(y, 3.75, 4.4, 8.4, tiles, barn, cap="937064")
    south, north = side("S", y), side("N", y)
    plinth(south, (-11, -4.6), (-3.2, 5.35), (9.15, 11), colour=tar)
    plinth(north, (-11, -9.15), (-5.35, 4.3), (5.7, 11), colour=tar)
    plinth(side("W", 11), (-y, y), colour=tar)
    plinth(side("E", 11), (-y, y), colour=tar)
    for u in (-9.3, -6.5, -1.4, 1.4):
        window(south, u, 1.15, 1, 1.15, frame, sill=None)
        for s in (-0.93, 0.93):
            pane(south, u + s, 1.05, 0.5, 1.35, green, lift=0.08)
    pane(south, -3.9, 0, 1.4, 2.35, frame, lift=0.06)
    pane(south, -3.9, 0, 1.1, 2.15, green)
    for u in (9, 2):
        window(north, u, 1.15, 1, 1.15, frame, sill=None)
    pane(north, 5, 0, 1.1, 2.15, green)
    for wall, u in ((south, 7.25), (north, -7.25)):
        pane(wall, u, 0, 3.8, 3, "a4988a", lift=0.06, peak=1.3)
        for s in (-1, 1):
            add([(u + s * 0.04, 0, 0.12), (u + s * 1.7, 0, 0.12), (u + s * 1.7, 3, 0.12), (u + s * 0.04, 4, 0.12)], [(0, 1, 2, 3)[::s]], STILL, green, wall)
        pane(wall, u, 5.5, 0.8, 1, GLASS, WINDOW)
    window(side("W", 11), 0, 3.6, 0.9, 1, frame, sill=None)
    window(side("E", 11), 0, 1.6, 1.2, 0.95, frame, sill=None)
    for u in (-8.6, 0.6):
        chimney(u, 0, 6.1, 1, 0.75, 1.7)


def tower():
    wall, x, y, top = "b3aa9c", 8, 6, 28.5
    points = [(sx * x, sy * y, z) for z in (0, 4, top) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    add(points, [(i + k, i + (k + 1) % 4, i + 4 + (k + 1) % 4, i + 4 + k) for i in (0, 4) for k in range(4)], WALL, wall)
    for way, far, half in (("S", y, x), ("N", y, x), ("E", x, y), ("W", x, y)):
        face, front = side(way, far), way in "SN"
        pane(face, 0, 0.35, 2 * half - 1.6, 2.6, "4f5d68", WINDOW)
        pane(face, 0, 3.15, 2 * half, 0.35, "c4bdb1", lift=0.08)
        for floor in range(7):
            z = 4.75 + 3.35 * floor
            for u in ((-half / 2 + 0.1, half / 2 - 0.1) if front else (0,)):
                pane(face, u, z, half - 1.3 if front else half + 2.2, 1.6, "5b6974", WINDOW)
            if front:
                pane(face, 0, z - 0.75, 2 * half - 1.1, 0.5, "a08f82", lift=0.06)
    # the parapet, the gravel behind it, and the lift's machine room
    box((0, 0, top - 0.35), (2 * x + 0.3, 2 * y + 0.3, 0.95), ROOF, "b0a99c", sides="NSEW")
    ring = [(sx * (x + 0.15 - d), sy * (y + 0.15 - d), top + 0.6 - dz) for d, dz in ((0, 0), (0.45, 0), (0.45, 0.5)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    add(ring, [(i + k, i + (k + 1) % 4, i + 4 + (k + 1) % 4, i + 4 + k) for i in (0, 4) for k in range(4)] + [(8, 9, 10, 11)], ROOF, lambda p, c: "bdb6aa" if c.z > top + 0.55 else "8d8a84")
    box((-1.5, 0.8, top + 0.1), (6, 5, 2.4), ROOF, "a19a8f")
    box((-1.5, 0.8, top + 2.5), (6.3, 5.3, 0.3), ROOF, "b3aca0")


# ---- landmarks

def church():
    stone, trim, slate, glass, gold, dark = "b7ab95", "a3967f", "616a75", "52606f", "b8994f", "575650"
    # the tower stands at the west end, the choir looks east; a low aisle on either side of the nave
    tiles = lambda p, c: blend("59616b", "6d757f", (p.z - 5) / 9)      # noqa: E731
    walls(6.75, 3.6, 9.2, 13.8, stone, Matrix.Translation((1.25, 0, 0)), part=STILL, sides="EW", foot=5)
    walls(2.7, 3.1, 7.8, 11.6, stone, Matrix.Translation((10.6, 0, 0)), part=STILL, sides="SN")
    roof(6.75, 3.6, 9.2, 13.8, slate, Matrix.Translation((1.25, 0, 0)), part=STILL, ends="E", gables=0.25, cap="6f7882")
    roof(2.7, 3.1, 7.8, 11.6, slate, Matrix.Translation((10.6, 0, 0)), part=STILL, ends="", gables=0, over=0.35, cap="6f7882")
    arc = [(k - 2.5) * math.pi / 5 for k in range(6)]
    ring = lambda r, z: [(13.3 + r * math.cos(t), r * math.sin(t), z) for t in arc]      # noqa: E731
    add(ring(3.1, 0) + ring(3.1, 1.3) + ring(3.1, 7.8), [(i + k, i + k + 1, i + k + 7, i + k + 6) for i in (0, 6) for k in range(5)], STILL, stone, crease=20)
    add(ring(3.45, 7.35) + ring(3.45, 7.5) + [(13.3, 0, 11.75)], [f for k in range(5) for f in ((k, k + 1, k + 7, k + 6), (k + 6, k + 7, 12))], STILL, slate, crease=20)
    for t in (-1, 0, 1):
        t *= math.pi / 5
        pane(Matrix.Translation((13.3, 0, 0)) @ Matrix.Rotation(t, 4, "Z") @ side("E", 3.1 * math.cos(math.pi / 10)), 0, 2.6, 0.8, 2.6, glass, WINDOW, peak=0.75, arch=1)
    for way, s in (("S", -1), ("N", 1)):
        wall, high, choir = side(way, 5.9), side(way, 3.6), side(way, 3.1)
        points = [(x, s * y, z) for x in (-5.5, 8) for y, z in ((5.9, 0), (5.9, 1.3), (5.9, 5), (3.6, 7.3), (3.6, 0))]
        shell = [(0, 5, 6, 1), (1, 6, 7, 2), (0, 1, 2, 3, 4), (5, 9, 8, 7, 6)]
        add(points, shell if s < 0 else [f[::-1] for f in shell], STILL, stone)
        eaves = [(x, s * y, z) for x in (-5.65, 8.15) for y, z in ((6.3, 4.6), (6.3, 4.75), (3.6, 7.45), (3.6, 7.3))]
        shell = [(0, 4, 5, 1), (1, 5, 6, 2), (4, 7, 6, 5), (0, 1, 2, 3)]
        add(eaves, shell if s < 0 else [f[::-1] for f in shell], STILL, tiles)
        pane(high, -1.25 * s if s > 0 else 1.25, 7.3, 13.5, 1.8, stone, lift=0)
        for k, x in enumerate((-3.7, -0.35, 3, 6.35)):
            pane(wall, -s * x, 1.45, 1.35, 2, "c5baa6", lift=0.06, peak=1.15, arch=2)
            pane(wall, -s * x, 1.6, 1.0, 1.85, glass, WINDOW, peak=0.9, arch=2)
            disc(high, -s * x, 8.3, 0.45, 8, glass, lift=0.06)
            if k:
                box(wall @ Vector((-s * (x - 1.7), 0, 0.4)), (0.6, 0.9, 4.2), STILL, trim, sides="SEWT" if s < 0 else "NEWT", top=0.72)
        for x in (9.6, 11.9):
            pane(choir, -s * x, 2.6, 0.8, 2.6, glass, WINDOW, peak=0.75, arch=1)
    x, west, place = -9, side("W", 12.5), Matrix.Translation((-9, 0, 0))
    lathe((x, 0, 0), [(3.5 * math.sqrt(2), 0), (3.5 * math.sqrt(2), 1.5), (3.5 * math.sqrt(2), 18.6)], 4, STILL, stone, crease=30)
    for z in (7, 12.4):
        lathe((x, 0, z), [(3.5 * math.sqrt(2), 0), (3.68 * math.sqrt(2), 0.12), (3.68 * math.sqrt(2), 0.35), (3.5 * math.sqrt(2), 0.6)], 4, STILL, trim, crease=30, shades=False)
    lathe((x, 0, 18.4), [(3.5 * math.sqrt(2), 0), (3.85 * math.sqrt(2), 0.35), (3.85 * math.sqrt(2), 0.8), (3.3 * math.sqrt(2), 0.85)], 4, STILL, trim, crease=30, shades=False)
    for sx, sy in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
        box((x + sx * 3.35, sy * 3.35, 0), (1.1, 1.1, 11.8), STILL, trim, sides="NSEWT", top=0.72, shades=False)
    for way in "SNW":
        wall = side(way, 3.5 - (x if way == "W" else 0), x if way == "S" else -x if way == "N" else 0)
        for u in (-0.95, 0.95):
            pane(wall, u, 13.6, 1.15, 2.6, dark, peak=1, arch=2)
        disc(wall, 0, 10.4, 1.3, 16, "c5baa6", lift=0.06)
        disc(wall, 0, 10.4, 1.1, 16, gold)
    pane(west, 0, 0, 2.8, 3.3, "c5baa6", lift=0.06, peak=2.1, arch=2)
    pane(west, 0, 0, 2, 3, "6d5a4b", peak=1.6, arch=2)
    loft([[(sx * r, sy * r, z) for sx, sy in ((1, -b), (1, b), (b, 1), (-b, 1), (-1, b), (-1, -b), (-b, -1), (b, -1))] for r, z, b in ((3.75, 0, 0.94), (2.75, 1.7, 0.5), (1.95, 4.4, 0.42), (0, 13.2, 0.42))],
         STILL, lambda p, c: blend("59616b", "737b85", p.z / 13 - 1.45), place @ Matrix.Translation((0, 0, 19.2)), 30)
    beam((x, 0, 32), (x, 0, 34.6), 0.11, STILL, gold)
    beam((x, -0.75, 33.7), (x, 0.75, 33.7), 0.11, STILL, gold)
    ball((x, 0, 32.4), (0.3, 0.3, 0.3), 8, STILL, gold)


def belfry():
    brick, pale, dark, gold, slate, tiles, root = "a5937c", "bfb29c", "635d55", "b59a58", "676a70", "866357", math.sqrt(2)

    def arches(wall, us, z, w, h, peak, rim=True):
        for u in us:
            if rim:
                pane(wall, u, z - 0.2, w + 0.5, h + 0.2, pale, lift=0.06, peak=peak + 0.25, arch=1)
            pane(wall, u, z, w, h, dark, WINDOW, peak=peak, arch=1)
    # the halls, around the foot of the tower
    points = [(sx * 13, sy * 9, z) for z in (0, 1.5, 8.2) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    add(points, [(i + k, i + (k + 1) % 4, i + 4 + (k + 1) % 4, i + 4 + k) for i in (0, 4) for k in range(4)], STILL, brick)
    box((0, 0, 8.0), (26.6, 18.6, 0.5), STILL, pale, sides="NSEW", shades=False)
    points = [(-13.6, -9.6, 8.5), (13.6, -9.6, 8.5), (13.6, 9.6, 8.5), (-13.6, 9.6, 8.5), (-7.5, 0, 13.4), (7.5, 0, 13.4)]
    add(points, [(0, 1, 5, 4), (1, 2, 5), (2, 3, 4, 5), (3, 0, 4)], STILL, tiles)
    for way in "SN":
        arches(side(way, 9), (-9.4, -5.6, 5.6, 9.4), 2.2, 1.7, 2.6, 1.3)
        arches(side(way, 9), (0,), 0.2, 3.2, 3.6, 2.2)
    for way in "EW":
        arches(side(way, 13), (-4.6, 0, 4.6), 2.2, 1.7, 2.6, 1.3, rim=False)
    # the tower: two square stages with their pinnacles, then the octagon
    lathe((0, 0, 0), [(5.5 * root, 9), (5.5 * root, 14), (5.5 * root, 30)], 4, STILL, brick, crease=30)
    lathe((0, 0, 15), [(5.5 * root, 0), (5.72 * root, 0.2), (5.5 * root, 0.8)], 4, STILL, pale, crease=30, shades=False)
    lathe((0, 0, 29.6), [(5.5 * root, 0), (6.2 * root, 0.7), (6.2 * root, 1.8)], 4, STILL, pale, crease=30, ends=(0, 1), shades=False)
    lathe((0, 0, 31.4), [(4.5 * root, 0), (4.5 * root, 3), (4.5 * root, 12.2)], 4, STILL, brick, crease=30)
    lathe((0, 0, 43), [(4.5 * root, 0), (5.1 * root, 0.6), (5.1 * root, 1.6)], 4, STILL, pale, crease=30, ends=(0, 1), shades=False)
    for way in "SNEW":
        low, high = side(way, 5.5), side(way, 4.5)
        arches(low, (-2.35, 2.35), 17.4, 1.9, 7.2, 1.7)
        arches(high, (-1.5, 1.5), 38.6, 1.4, 2.8, 1.1, rim=False)
        disc(high, 0, 35, 2.1, 12, pale, lift=0.06)
        disc(high, 0, 35, 1.8, 16, gold)
    for sx in (-1, 1):
        for sy in (-1, 1):
            lathe((sx * 5.2, sy * 5.2, 31.3), [(1, 0), (1, 3.9), (0, 8.8)], 6, STILL, lambda p, c: slate if c.z > 35.3 else pale, crease=50, shades=False)
            box((sx * 4.5, sy * 4.5, 44.6), (1.1, 1.1, 3.4), STILL, slate, sides="NSEW", top=0, shades=False)
    lathe((0, 0, 44.5), [(4.2, 0), (4.2, 9.2)], 8, STILL, brick, crease=20)
    for k in range(8):
        arches(Matrix.Rotation(k * math.pi / 4, 4, "Z") @ side("S", 4.2 * math.cos(math.pi / 8)), (0,), 46.6, 1.3, 4.4, 1.2, rim=False)
    lathe((0, 0, 53.4), [(4.85, 0.3), (4.85, 1.5), (0, 2.2)], 8, STILL, pale, crease=30, shades=False)
    for k in range(8):
        t = (k + 0.5) * math.pi / 4
        box((4.55 * math.cos(t), 4.55 * math.sin(t), 54.7), (0.6, 0.6, 1.9), STILL, pale, sides="NSEW", top=0, shades=False)
    lathe((0, 0, 54.6), [(1.5, 0), (1.3, 1.6), (0.5, 3.2), (0, 6.4)], 7, STILL, slate, crease=50)


def mill():
    wood, dark, cloth, brick, roofing = "8a6d58", "6b5546", "cdc4b0", "9c7462", "75604f"
    lathe((0, 0, 0), [(4.9, 0), (4.5, 0.45), (3.4, 0.95), (0, 1.25)], 22, STILL, lambda p, c: blend("727f5e", "8d9871", p.z), crease=60)
    for sx, sy in ((1, 1), (-1, 1), (-1, -1), (1, -1)):
        box((2.45 * sx, 2.45 * sy, 0.6), (1, 1, 1), STILL, brick, top=0.9)
        beam((2.45 * sx, 2.45 * sy, 1.7), (0.35 * sx, 0.35 * sy, 4.6), 0.24, STILL, dark, 5)
    for s in (-1, 1):
        beam((-2.7, -2.7 * s, 1.7), (2.7, 2.7 * s, 1.7), 0.26, STILL, dark, 5, ends=(1, 1))
    lathe((0, 0, 1.4), [(0.5, 0), (0.45, 3.4)], 10, STILL, dark)
    # the body turns on that post: boards upright, darker towards the foot
    body = Matrix.Translation((0, 0.3, 4.6))
    planks = lambda p, c: blend("755b49", wood, 0.55 + 0.5 * math.sin(c.x * 9.1 + c.y * 7.3) + (p.z - 7) / 9)      # noqa: E731
    for way, far, half in (("S", 3.1, 2.4), ("N", 3.1, 2.4), ("E", 2.4, 3.1), ("W", 2.4, 3.1)):
        for k in range(6):
            pane(body @ side(way, far), (k - 2.5) * half / 3, 0, half / 3, 6.4, planks, lift=0)
    add([(-2.4, -2.8, 4.6), (2.4, -2.8, 4.6), (2.4, 3.4, 4.6), (-2.4, 3.4, 4.6)], [(3, 2, 1, 0)], STILL, dark)
    gable = [(-2.75, 6.35), (-2.7, 6.6), (-2.25, 7.9), (-1.3, 8.85), (0, 9.4), (1.3, 8.85), (2.25, 7.9), (2.7, 6.6), (2.75, 6.35)]
    loft([[(u, y, z) for u, z in gable[::-1]] for y in (-3.4, 3.4)], STILL, lambda p, c: wood if abs(c.y - 0.3) > 3.3 else blend(roofing, "8d7867", (p.z - 11) / 3), body, 50, ends=(1, 1))
    for way in "EW":
        window(side(way, 2.4), 0.3 if way == "E" else -0.3, 8, 0.8, 0.9, "c4bcac", sill=None)
    door = side("N", 3.4)
    pane(door, 0, 5.0, 1.3, 2.3, "c4bcac", lift=0.06)
    pane(door, 0, 5.0, 1.05, 2.1, "617064")
    # the stairs, and the pole that turns it all into the wind
    for s in (-1, 1):
        beam((s * 0.6, 3.4, 4.9), (s * 0.6, 7.4, 0.5), 0.12, STILL, dark, 4)
    for k in range(8):
        t = (k + 0.5) / 8
        box((0, 3.4 + 4 * t, 4.85 - 4.4 * t), (1.2, 0.34, 0.09), STILL, "a08975", sides="NT")
    beam((0, 3.3, 4.7), (0, 8.4, 1.1), 0.2, STILL, dark, 5, 0.14, ends=(0, 1))
    hub = Vector((0, -3.9, 11.6))
    beam((0, -2.4, 11.6), hub + Vector((0, -0.5, 0)), 0.4, ROTOR, dark, 8, ends=(0, 1))
    for k in range(4):
        turn = Matrix.Translation(hub) @ Matrix.Rotation(math.pi / 4 + k * math.pi / 2, 4, "Y")
        box(hub, (0.32, 0.26, 8.6), ROTOR, dark, turn=turn.to_3x3().to_4x4(), top=0.55, sides="NSEWT")
        # the sail bellies between the stock and its far edge; the lattice shows over it
        sail = [(x, y, z) for z in (1.4, 8.3) for x, y in ((0.12, -0.04), (0.95, 0.12), (1.75, 0))]
        front = [(0, 1, 4, 3), (1, 2, 5, 4)]
        add(sail, front, ROTOR, cloth, turn)
        add([(x, y + 0.03, z) for x, y, z in sail], [f[::-1] for f in front], ROTOR, cloth, turn)
        add([(x, y, z) for z in (1.4, 8.3) for x, y in ((-0.45, 0.1), (-0.12, -0.04))], [(0, 1, 3, 2), (2, 3, 1, 0)], ROTOR, "a58f7a", turn)
        for z in (1.4, 3.1, 4.8, 6.5, 8.2):
            add([(x, y - 0.05, z + dz) for dz in (0, 0.13) for x, y in ((0.12, -0.04), (0.95, 0.12), (1.8, 0))], front, ROTOR, "8f7965", turn)
        add([(x, -0.06, z) for z in (1.4, 8.33) for x in (1.7, 1.83)], [(0, 1, 3, 2)], ROTOR, "8f7965", turn)
    return hub, 2


def lighthouse():
    white, red, iron, n = "cdc9c0", "a5574b", "8d6058", 20
    lathe((0, 0, 0), [(5, 0), (5, 0.9), (4.4, 1)], n, STILL, STONE, crease=40, shades=False)
    lathe((0, 0, 0), [(4.45, 0.9), (4, 5), (3.65, 11.5)], n, STILL, white)
    lathe((0, 0, 0), [(3.65, 11.5), (3.12, 21.5)], n, STILL, red)
    lathe((0, 0, 0), [(3.12, 21.5), (2.8, 30.4), (3.75, 32)], n, STILL, white)
    lathe((0, 0, 0), [(3.95, 32), (3.95, 32.5), (0, 32.52)], n, STILL, "b9b4aa", crease=40)
    for k in range(10):
        t = (k + 0.5) / 10 * math.tau
        beam((3.75 * math.cos(t), 3.75 * math.sin(t), 32.5), (3.75 * math.cos(t), 3.75 * math.sin(t), 33.7), 0.07, STILL, iron)
    lathe((0, 0, 33.6), [(3.82, 0), (3.82, 0.14), (3.62, 0.14)], n, STILL, iron, crease=40, shades=False)
    lathe((0, 0, 32.4), [(2.2, 0), (2.1, 1.1)], 12, STILL, white)
    lathe((0, 0, 33.5), [(1.95, 0), (1.95, 2.9)], 12, WINDOW, "d3c190")
    lathe((0, 0, 36.4), [(2.1, -0.1), (2.4, 0), (2.05, 1), (1.2, 1.9), (0.25, 2.4)], 14, STILL, red, crease=60)
    ball((0, 0, 39), (0.4, 0.4, 0.4), 10, STILL, red)
    beam((0, 0, 39.2), (0, 0, 40), 0.07, STILL, iron)
    pane(side("S", 4.42), 0, 1, 1.5, 2.6, "6a7168", lift=0.1)
    for way, z, r in (("S", 9, 3.76), ("E", 15, 3.45), ("S", 19, 3.24), ("W", 12, 3.6), ("E", 25, 2.98), ("N", 17, 3.34)):
        pane(side(way, r), 0, z, 0.8, 1.4, GLASS, WINDOW, lift=0.06)


def atomium():
    r, edge, middle = 9, 84 / math.sqrt(3), Vector((0, 0, 51))
    stand = Vector((1, 1, 1)).rotation_difference(Vector((0, 0, 1))).to_matrix()
    nodes = [stand @ (Vector((x, y, z)) * edge / 2) + middle for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    for o in (*nodes, middle):           # polished steel: the sky above, the ground below, a dark line where they meet
        ball(o, (r, r, r), 46, STILL, lambda p, c, o=o: blend("7d878f", "c6cdd2", ((p.z - o.z) / r + 0.6) / 1.35))
    pairs = [(p, q) for i, p in enumerate(nodes) for q in nodes[i + 1:] if abs((p - q).length - edge) < 0.1] + [(p, middle) for p in nodes]
    for p, q in pairs:
        way = (q - p).normalized() * (r - 0.4)
        beam(p + way, q - way, 1.55, STILL, "a3acb3", 8)
    low = sorted(nodes, key=lambda p: p.z)[1:4]
    for p in low:
        beam((p.x * 1.12, p.y * 1.12, 0), p, 1.5, STILL, "8d979e", 8, 1.2)
    lathe((0, 0, 0), [(13, 0), (13, 2.6), (13.6, 2.7), (13.6, 3.3), (0, 3.9)], 20, STILL, lambda p, c: "7f8a92" if c.z < 2.6 else "b5b6b2", crease=40)


def lion():
    stone, top = "b3aa98", 24.5
    grass = lambda p, c: blend("687556", "8d9971", p.z / top * 0.8 + 0.1 + 0.25 * noise.noise(p / 14))      # noqa: E731
    lathe((0, 0, 0), [(36, 0), (33.4, 1.3), (22, 11), (10.5, 23.4), (8.2, top)], 26, STILL, grass, crease=60, ends=(0, 1))
    lathe((0, 0, 0), [(36.4, 0), (36.4, 0.6), (35.6, 0.7)], 26, STILL, "a39b83", crease=40, shades=False)
    # the stairs: a flight, a landing, a flight
    foot, head = Vector((0, -33.6, 1.5)), Vector((0, -8.8, 23.9))
    for k in range(16):
        a, b, wide = foot.lerp(head, k / 16), foot.lerp(head, (k + 1) / 16), 2 if k == 8 else 1.45
        add([p + Vector((x, 0, 0.9)) for p in (a, b) for x in (-wide, wide)], [(0, 1, 3, 2)], STILL, "bdb4a3" if k % 2 else "aaa08f")
    for s in (-1, 1):
        beam(foot + Vector((s * 1.65, 0, 1.2)), head + Vector((s * 1.65, 0, 1.2)), 0.16, STILL, "8f8878")
    box((0, 0, top - 0.1), (13, 13, 1), STILL, "a39a88")
    box((0, 0, top + 0.9), (11.4, 11.4, 0.6), STILL, stone)
    box((0, 0, top + 1.5), (9.4, 9.4, 2.9), STILL, stone, sides="NSEW", top=0.96)
    box((0, 0, top + 4.4), (10.2, 10.2, 0.7), STILL, "bfb6a4")
    # it looks towards France, a paw on the globe
    turn = Matrix.Translation((0, 0, 29.6)) @ Matrix.Rotation(math.radians(150), 4, "Z") @ Matrix.Scale(2.15, 4)
    parts = [(0, -2.7, 3.15, 0.95), (0, -1.4, 3.15, 0.82), (0, -0.2, 3.25, 0.92), (0, 1, 3.5, 1.1), (0, 2, 4.1, 1.3), (0, 2, 5, 1.1),
             (0.1, -3.6, 3.3, 0.45), (0.25, -4.2, 2.8, 0.4), (0.3, -4.5, 2.1, 0.4), (0.3, -4.6, 1.4, 0.48)]
    for s, y in ((-1, -2.9), (1, -2.3), (-1, 1.7)):
        parts += [(s * 0.6, y, 2.3, 0.62), (s * 0.68, y - 0.12, 1.45, 0.45), (s * 0.68, y - 0.05, 0.8, 0.42), (s * 0.68, y + 0.2, 0.35, 0.44)]
    parts += [(0.62, 2.3, 2.7, 0.6), (0.76, 2.9, 2.2, 0.48), (0.8, 3.35, 1.75, 0.48)]
    bronze = lambda p, c: blend("5f625a", "82857a", (p.z - 30) / 12)      # noqa: E731
    puff([(*(turn @ Vector(p[:3])), p[3] * 2.15) for p in parts], 200, STILL, bronze, 0.3, even=1)
    for p, r, n in (((0, 3.15, 5.05), 0.92, 18), ((0, 3.95, 4.75), 0.5, 11), ((0.8, 3.4, 0.76), 0.78, 16)):
        ball(turn @ Vector(p), [r * 2.15] * 3, n, STILL, bronze)


def turbine():
    white, red = "afb7ba", "a8564c"
    lathe((0, 0, 0), [(4.4, 0), (4.4, 0.5), (3.1, 0.6)], 16, STILL, "a9a79f", crease=40, shades=False)
    lathe((0, 0, 0), [(3.1, 0.5), (2.85, 18), (2.5, 55), (1.9, 98.2)], 16, STILL, white)
    # the nacelle, with its cooler on the back
    loft([around(y, 0, z, w, h, 12, square=0.6) for y, z, w, h in ((-4.5, 100, 1.5, 1.6), (-3.6, 100, 1.85, 1.95), (3.6, 100.1, 1.85, 1.95), (6.2, 100.2, 1.55, 1.6), (6.7, 100.2, 1.1, 1.2))], STILL, white, crease=50, ends=(1, 1))
    box((0, 5.2, 101.9), (3.2, 0.5, 1.5), STILL, "a5abad", sides="NSEWT")
    lathe((0, 3.2, 102), [(0.45, 0), (0.45, 1.1), (0, 1.5)], 8, BEACON, "a5483d")
    hub = Vector((0, -6.4, 100))
    lathe(hub, [(1.55, -2.1), (1.95, -1), (2, 0.4), (1.5, 1.9), (0.7, 2.7), (0, 3)], 16, ROTOR, white, Matrix.Rotation(math.pi / 2, 4, "X"))
    for k in range(3):
        turn, rings = Matrix.Translation(hub) @ Matrix.Rotation(k * math.tau / 3, 4, "Y"), []
        for z, chord, thick, twist, bow in ((1.2, 2, 1.8, 50, 0), (9.5, 5.6, 1.1, 22, 0), (18, 5, 0.8, 13, -0.1), (30, 3.9, 0.5, 7, -0.5), (36, 3.2, 0.4, 5, -0.8), (43.5, 2.1, 0.22, 2, -1.3), (45, 0.5, 0.1, 1, -1.4)):
            tilt = Matrix.Rotation(math.radians(twist), 3, "Z")
            rings.append([tilt @ Vector((chord * a, thick * b, 0)) + Vector((0, bow, z)) for a, b in ((-0.3, 0), (-0.18, -0.42), (0.12, -0.5), (0.7, 0), (0.12, 0.42), (-0.18, 0.4))])
        loft(rings, ROTOR, lambda p, c: red if (c - hub).length > 36.2 else white, turn, 60, (0, 1))
    return hub, 2


# ---- what flies

def around(y, x, z, wide, tall, n, phase=0.5, square=1.0):
    """A ring across the way it flies; the lower the square, the closer to a rounded rectangle."""
    bent = lambda v: math.copysign(abs(v) ** square, v)      # noqa: E731
    return [(x + wide * bent(math.sin((k + phase) / n * math.tau)), y, z + tall * bent(math.cos((k + phase) / n * math.tau))) for k in range(n)]


def stripe(rings, k, low, high, colour, part=STILL):
    """A line painted along one face of such a skin, on both its sides, from one height of that face to another."""
    n = len(rings[0])
    for a, b, turned in ((k, k + 1, -1), (n - 1 - k, n - 2 - k, 1)):
        points = []
        for ring in rings:
            middle, a_, b_ = sum((Vector(p) for p in ring), Vector()) / n, Vector(ring[a % n]), Vector(ring[b % n])
            points += [middle + (a_.lerp(b_, t) - middle) * 1.012 for t in (low, high)]
        add(points, [(i, i + 1, i + 3, i + 2)[::turned] for i in range(0, len(points) - 2, 2)], part, colour, crease=75, shades=False)


def foil(stations, part, colour, ends=(0, 1), crease=60):
    """A wing or a fin through stations, each (leading edge, chord, thickness, which way is up): round above, nearly flat below."""
    rings = []
    for lead, chord, thick, up in stations:
        rings.append([Vector(lead) + Vector((0, -chord * back, 0)) + Vector(up).normalized() * thick * rise for back, rise in ((0, 0), (0.09, 0.4), (0.38, 0.55), (1, 0.03), (0.38, -0.35))])
    loft(rings, part, colour, crease=crease, ends=ends)


def lamp(p, r, part, colour):
    add([(p[0], p[1], p[2] + r), (p[0] - r, p[1] - r, p[2] - r), (p[0] + r, p[1] - r, p[2] - r), (p[0], p[1] + r, p[2] - r)], [(0, 1, 2), (0, 2, 3), (0, 3, 1), (3, 2, 1)], part, colour, solid=True)


def lamps(tip, back, r):
    lamp((-tip[0] - r * 0.6, *tip[1:]), r, RED, "d0574a")
    lamp((tip[0] + r * 0.6, *tip[1:]), r, GREEN, "6cc796")
    lamp(back, r, STROBE, "e6e6e6")


def airliner():
    white, belly, accent, glass, metal, silver = "d0d3d6", "a8b0b8", "bd9450", "4b5661", "565c63", "b3bac0"
    skin = [(18.7, -0.62, 0.06), (18.3, -0.58, 0.55), (17.1, -0.36, 1.22), (16.1, -0.18, 1.58), (14.8, -0.05, 1.86), (13, 0, 1.98), (-8.4, 0, 1.98), (-12, 0.32, 1.62), (-15.4, 0.85, 1), (-18.9, 1.35, 0.2)]
    rings = [around(y, 0, z, r, r, 14) for y, z, r in skin]
    loft(rings, STILL, lambda p, c: glass if 16.1 < c.y < 17.1 and c.z > 0 else white if c.z > -0.9 or c.y < -9 else belly, ends=(0, 1))
    stripe(rings[5:7], 2, 0.1, 0.4, "5d6a76", WINDOW)
    for s in (-1, 1):
        foil([((s * 1.3, 5.6, -0.95), 8.6, 0.9, (0, 0, 1)), ((s * 6.3, 2.5, -0.5), 4.7, 0.5, (0, 0, 1)), ((s * 16.1, -3.2, 0.35), 1.8, 0.2, (0, 0, 1)), ((s * 16.8, -3.75, 0.7), 1.45, 0.16, (-s * 0.6, 0, 0.8)), ((s * 17.4, -4.8, 2.5), 0.7, 0.1, (-s, 0, 0.15))],
             STILL, lambda p, c: accent if c.z > 0.95 else silver)
        foil([((s * 0.4, -13.7, 1.15), 4.4, 0.4, (0, 0, 1)), ((s * 6.4, -17.2, 1.75), 1.7, 0.16, (0, 0, 1))], STILL, silver)
        place = Matrix.Translation((s * 5.9, 1.2, -1.75)) @ Matrix.Rotation(-math.pi / 2, 4, "X")
        lathe((0, 0, 0), [(0.55, -0.4), (1.1, 1.7), (1.18, 3.4), (1.04, 4.5), (0.88, 4.45)], 12, STILL, lambda p, c: metal if c.y < 1.2 else silver if c.y > 5.6 else white, place, ends=(1, 0))
        for y, r, n, colour in ((5.3, 0.95, 12, metal), (5.4, 0.3, 6, silver)):
            add([(s * 5.9 + p[0], y, -1.75 + p[2]) for p in around(0, 0, 0, r, r, n)], [tuple(range(n))], STILL, colour)
        foil([((s * 5.9, 4.6, -0.75), 4.2, 0.3, (1, 0, 0)), ((s * 5.9, 3.2, -0.25), 2.6, 0.25, (1, 0, 0))], STILL, silver, ends=(0, 0))
    foil([((0, -9.4, 1.7), 8, 0.3, (1, 0, 0)), ((0, -12.1, 2.7), 5.7, 0.42, (1, 0, 0)), ((0, -16.6, 7.85), 2.5, 0.22, (1, 0, 0))], STILL, accent)
    lamps((17.2, -5.2, 1.6), (0, -19, 1.35), 0.36)


def prop():
    white, red, glass, dark = "d0cec6", "a96456", "4f5b66", "5a5e64"
    skin = [(3.5, -0.02, 0.36, 0.36), (3.3, 0, 0.5, 0.5), (2.1, 0, 0.62, 0.62), (1.45, 0.08, 0.66, 0.74), (0.75, 0.22, 0.68, 0.9), (-0.7, 0.24, 0.66, 0.88), (-1.6, 0.2, 0.52, 0.66), (-4.1, 0.42, 0.12, 0.2)]
    rings = [around(y, 0, z, w, h, 14, square=0.85) for y, z, w, h in skin]
    loft(rings, STILL, lambda p, c: glass if c.z > 0.42 and 0.75 < c.y < 1.45 else white, ends=(1, 1), crease=50)
    stripe(rings[4:7], 2, 0.02, 0.8, glass)
    stripe(rings[1:], 3, 0.3, 0.75, red)
    foil([((x * s, y, z), chord, thick, (0, 0, 1)) for s, x, y, z, chord, thick in ((-1, 5.5, 0.95, 1.33, 0.8, 0.08), (-1, 5.3, 1.15, 1.3, 1.15, 0.18), (-1, 2.8, 1.35, 1.2, 1.65, 0.28), (1, 0, 1.35, 1.12, 1.65, 0.3), (1, 2.8, 1.35, 1.2, 1.65, 0.28), (1, 5.3, 1.15, 1.3, 1.15, 0.18), (1, 5.5, 0.95, 1.33, 0.8, 0.08))],
         STILL, lambda p, c: red if abs(c.x) > 5.3 else white, ends=(1, 1))
    foil([((s * x, -3.25 + 0.3 * (not x), 0.5), 0.75 + 0.35 * (not x), 0.1, (0, 0, 1)) for s, x in ((-1, 1.65), (1, 0), (1, 1.65))], STILL, white, ends=(1, 1))
    for s in (-1, 1):
        beam((s * 0.6, 0.6, -0.4), (s * 2.7, 0.6, 1.12), 0.06, STILL, white, 4)
        beam((s * 0.4, 0.5, -0.5), (s * 1.05, 0.35, -1.15), 0.06, STILL, white, 4)
        ball((s * 1.1, 0.35, -1.15), (0.13, 0.36, 0.22), 14, STILL, dark)
    ball((0, 2.5, -1.1), (0.12, 0.32, 0.2), 12, STILL, dark)
    beam((0, 2.5, -0.5), (0, 2.5, -1.1), 0.06, STILL, white, 4)
    foil([((0, -2.2, 0.55), 2, 0.1, (1, 0, 0)), ((0, -2.95, 0.85), 1.25, 0.14, (1, 0, 0)), ((0, -3.65, 2.1), 0.7, 0.08, (1, 0, 0))], STILL, red)
    lamps((5.5, 0.6, 1.33), (0, -4.3, 0.6), 0.1)
    hub = Vector((0, 3.62, 0))
    lathe(hub, [(0.3, -0.12), (0.26, 0.12), (0, 0.45)], 12, ROTOR, red, Matrix.Rotation(-math.pi / 2, 4, "X"))
    for s in (-1, 1):
        turn = Matrix.Rotation(s * math.pi / 2, 4, "Y")
        add([(x, y, z) for y in (-0.03, 0.03) for x, z in ((-0.08, 0), (0.08, 0), (0.13, 0.5), (0.1, 1), (0.04, 1.15), (-0.06, 1.15), (-0.12, 0.5))], [tuple(range(7)), tuple(range(7, 14))[::-1]], ROTOR, dark, Matrix.Translation(hub) @ turn)
    return hub, 2


def heli():
    yellow, red, glass, dark = "c9a24f", "a96050", "4a5864", "5c6066"
    skin = [(5, -0.42, 0.05, 0.05), (4.75, -0.38, 0.42, 0.38), (4.1, -0.25, 0.82, 0.78), (2.9, 0, 1.14, 1.14), (1.4, 0.12, 1.25, 1.32), (-0.4, 0.18, 1.22, 1.3), (-1.7, 0.45, 0.8, 0.9), (-2.8, 0.7, 0.4, 0.46), (-6, 0.95, 0.24, 0.27)]
    rings = [around(y, 0, z, w, h, 14, square=0.9) for y, z, w, h in skin]
    loft(rings, STILL, lambda p, c: glass if 1.4 < c.y < 4.75 and c.z > np.interp(c.y, [r[0] for r in skin[::-1]], [r[1] for r in skin[::-1]]) else red if c.y < -2.8 else yellow, crease=60, ends=(0, 1))
    stripe(rings[4:7], 2, 0.1, 0.95, glass)
    stripe(rings[2:9], 4, 0.15, 0.75, red)
    loft([around(y, 0, z, w, h, 10, square=0.7) for y, z, w, h in ((1.3, 1.4, 0.3, 0.1), (0.8, 1.5, 0.55, 0.36), (-0.9, 1.5, 0.55, 0.36), (-1.9, 1.3, 0.35, 0.16))], STILL, red, crease=60, ends=(1, 1))
    # the tail rotor turns inside the fin
    fin = Matrix.Translation((0, -6.3, 1.25)) @ Matrix.Rotation(math.pi / 2, 4, "Y")
    lathe((0, 0, 0), [(0.62, -0.12), (0.82, -0.15), (0.82, 0.15), (0.62, 0.12)], 14, STILL, yellow, fin, crease=50)
    for s in (-1, 1):
        disc(fin @ Matrix.Translation((0, 0, s * 0.02)) @ (Matrix() if s > 0 else Matrix.Rotation(math.pi, 4, "X")), 0, 0, 0.72, 9, dark, lift=0)
    foil([((0, -5.95, 1.9), 0.9, 0.16, (1, 0, 0)), ((0, -6.6, 2.85), 0.5, 0.1, (1, 0, 0))], STILL, yellow)
    for s in (-1, 1):
        foil([((0, -4.7, 1), 0.6, 0.09, (0, 0, 1)), ((s * 1.4, -4.8, 1), 0.5, 0.07, (0, 0, 1))], STILL, yellow)
        foil([((s * 1.4, -4.5, 0.7), 0.9, 0.06, (1, 0, 0)), ((s * 1.4, -4.8, 1.5), 0.5, 0.05, (1, 0, 0))], STILL, red)
        beam((s * 1.25, 2.5, -1.7), (s * 1.25, -1.9, -1.7), 0.07, STILL, dark, 4, ends=(0, 1))
        beam((s * 1.25, 3, -1.45), (s * 1.25, 2.5, -1.7), 0.07, STILL, dark, 4, ends=(1, 0))
        for y in (1.4, -0.9):
            beam((0, y, -1.05), (s * 1.25, y, -1.68), 0.06, STILL, dark, 4)
    lamps((1.4, -5.3, 1), (0, -7.05, 1.3), 0.13)
    hub = Vector((0, 0, 2.25))
    lathe(hub, [(0.16, -0.5), (0.16, -0.05), (0.34, -0.03), (0.3, 0.1), (0, 0.2)], 9, ROTOR, dark)
    for k in range(4):
        turn = Matrix.Translation(hub) @ Matrix.Rotation(k * math.pi / 2 + 0.5, 4, "Z")
        add([(x, y, 0.02) for x, y in ((0.2, -0.07), (0.9, -0.17), (5.1, -0.17), (5.4, -0.05), (5.4, 0.1), (0.9, 0.12), (0.2, 0.07))], [tuple(range(7))], ROTOR, lambda p, c: "6d7177" if p.xy.length < 4.6 else "b9b5a8", turn)
        add([(x, y, -0.02) for x, y in ((0.2, -0.07), (0.9, -0.17), (5.1, -0.17), (5.4, -0.05), (5.4, 0.1), (0.9, 0.12), (0.2, 0.07))], [tuple(range(7))[::-1]], ROTOR, dark, turn)
    return hub, 3


CLOUDS = {               # a heap in the middle, a long one with its tower at the back, two hills
    "cloud1": [(-0.05, 0, 0.08, 0.35), (0.1, 0.05, 0.34, 0.23), (-0.42, 0.06, -0.06, 0.27), (0.42, -0.04, -0.02, 0.28), (-0.14, -0.24, -0.12, 0.23), (0.22, 0.25, -0.1, 0.23), (-0.72, 0, -0.17, 0.17), (0.74, 0.05, -0.17, 0.17), (0.26, -0.27, -0.17, 0.2)],
    "cloud2": [(-0.48, 0.05, 0.05, 0.32), (-0.42, 0, 0.28, 0.2), (-0.78, -0.05, -0.13, 0.19), (-0.08, -0.1, -0.1, 0.27), (0.3, 0.06, -0.13, 0.24), (0.6, -0.05, -0.17, 0.18), (0.84, 0.04, -0.22, 0.12), (-0.3, 0.26, -0.14, 0.21), (-0.45, -0.25, -0.15, 0.2)],
    "cloud3": [(-0.48, 0.12, 0.02, 0.3), (0.45, -0.1, 0.1, 0.32), (0, 0.02, -0.16, 0.23), (-0.78, 0.05, -0.18, 0.18), (0.79, -0.02, -0.15, 0.19), (0.3, 0.24, -0.15, 0.22), (-0.3, -0.22, -0.17, 0.2), (0.54, -0.05, 0.33, 0.19), (-0.36, 0.1, 0.22, 0.19)],
}


def cloud(name):
    """Its large lobes, with smaller ones that billow out of their upper side."""
    chance, balls = random.Random(name), []
    for x, y, z, r in CLOUDS[name]:
        balls.append((x, y, z, r))
        for k in range(11 if r > 0.25 else 6):
            t, up = (k + 0.7 * chance.random()) * 2.4, chance.uniform(-0.15, 0.95)
            out, small = 0.86 * r * math.sqrt(1 - up * up), r * chance.uniform(0.3, 0.44)
            balls.append((x + out * math.cos(t), y + out * math.sin(t), z + 0.86 * r * up, small))
    puff(balls, 1480, STILL, "ffffff", 0.018, -0.3, bend=0.2, blur=2)


# ---- what grows and grazes

def oak():
    lathe((0, 0, 0), [(0.9, 0), (0.6, 1.1), (0.5, 6)], 6, STILL, "84705c")
    puff([(0.2, 0.3, 10.2, 3.3), (-3.1, 0.8, 8.5, 2.45), (3.2, 0.9, 8.6, 2.3), (-0.9, -2.9, 8, 2.45), (2.3, -2.1, 7.6, 2.05), (0.2, 3.1, 8.2, 2.4), (-1.4, -0.9, 11.4, 2)], 236, LEAF, mottled("515f45", "8d9870", 4.6, 13.8, 2.9, 0.8), 0.25, bend=0.6)


def poplar():
    lathe((0, 0, 0), [(0.52, 0), (0.36, 3.4)], 5, STILL, "8c7d6a")
    # a flame, a little crooked
    rings = []
    for i, (r, z) in enumerate(((0.05, 2.5), (1.15, 3.3), (1.75, 5.3), (2.05, 7.9), (1.95, 10.6), (1.6, 13.3), (1.15, 15.8), (0.62, 18.1), (0.02, 20))):
        rings.append([])
        for k in range(9):
            t = (k + 0.5 * (i % 2)) / 9 * math.tau
            far = r * (1 + 0.24 * noise.noise(Vector((1.1 * math.cos(t), 1.1 * math.sin(t), z / 4.5))))
            rings[-1].append((far * math.cos(t) + 0.16 * math.sin(z / 2.6), far * math.sin(t) + 0.12 * math.cos(z / 3.3), z))
    loft(rings, LEAF, mottled("566446", "959f72", 1, 22, 3, 0.7), crease=180)


def fir():
    lathe((0, 0, 0), [(0.6, 0), (0.42, 3.2)], 4, STILL, "7d6957")
    # branches that droop between their tips, one skirt over the other: tips, the notches between them, the back of each branch
    for i, (z, tall, r, n) in enumerate(((2.1, 6.6, 3.9, 9), (4.9, 5.9, 3.35, 8), (7.6, 5.3, 2.75, 8), (10.2, 4.6, 2.15, 7), (12.6, 3.9, 1.55, 6), (14.8, 3.2, 0.95, 5))):
        tips, notches, backs = [], [], []
        for k in range(n):
            t, long = (k + 0.4 * i) / n * math.tau, r * (1 + 0.3 * noise.noise(Vector((k * 1.7, i * 2.3, 0.5))))
            u = t + math.pi / n
            tips.append((long * math.cos(t), long * math.sin(t), z - 0.17 * long))
            notches.append((0.8 * r * math.cos(u), 0.8 * r * math.sin(u), z + 0.08 * r))
            backs.append((0.55 * long * math.cos(t), 0.55 * long * math.sin(t), z + 0.48 * tall))
        out = [Vector((x, y, r * h)).normalized() for ring, h in ((tips, 0.75), (notches, 0.5), (backs, 0.7)) for x, y, _ in ring]
        faces = [f for k in range(n) for f in ((2 * n + k, k, n + k), (2 * n + k, n + k, 2 * n + (k + 1) % n), (n + k, (k + 1) % n, 2 * n + (k + 1) % n), (2 * n + k, 2 * n + (k + 1) % n, 3 * n))]
        add([*tips, *notches, *backs, (0, 0, z + tall)], faces, NEEDLE,
            lambda p, c, r=r, i=i: blend("445745", "808f6d", 0.1 + 0.6 * (p.xy.length / r - 0.4) + 0.07 * i + 0.6 * noise.noise(p / 1.9)), normals=[*out, Vector((0, 0, 1))])


def bush():
    puff([(-0.4, 0.15, 0.68, 0.72), (0.55, -0.25, 0.45, 0.55), (0.25, 0.5, 0.45, 0.5), (-0.2, -0.55, 0.36, 0.45), (-0.95, -0.1, 0.3, 0.38)], 111, LEAF, mottled("566446", "8f9970", -0.1, 1.5, 0.8, 0.8), 0.05, 0.04, bend=0.45, sunk=True)


LIMITS = {"oak": 260, "poplar": 160, "fir": 200, "bush": 110, "house": 200, "row": 200, "farm": 200, "tower": 200, "church": 700, "belfry": 700, "mill": 700, "lighthouse": 700, "atomium": 1400, "lion": 700,
          "turbine": 700, "airliner": 700, "prop": 700, "heli": 700, "cloud1": 1500, "cloud2": 1500, "cloud3": 1500}


def baked(tris, ground):
    """The light left at each corner: rays over its hemisphere, a hit weighing less the further it is. What turns neither shades
    the rest nor is shaded by it: its shade would stay behind."""
    size = max(abs(c) for t in tris for p in t[0] for c in p)
    reach = min(size, 14)
    trees = []
    for turning in (False, True):
        points = [p for t in tris if t[6] and (t[2] == ROTOR) == turning for p in t[0]]
        n = len(points)
        floor = [Vector(p) * 9 * size for p in ((-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0))] if ground and not turning else []
        trees.append(BVHTree.FromPolygons(points + floor, [(i, i + 1, i + 2) for i in range(0, n, 3)] + ([(n, n + 1, n + 2, n + 3)] if floor else [])))
    spiral = [(math.sqrt((i + 0.5) / RAYS), i * math.pi * (3 - math.sqrt(5))) for i in range(RAYS)]      # as many rays as the cosine asks

    def light(p, normal, centres, part):
        """The rays leave from just inside the triangles that share the corner, each in turn."""
        side_ = normal.orthogonal().normalized()
        up, starts, shade = normal.cross(side_), [p.lerp(c, 0.04) + normal * size * 0.002 for c in centres], 0
        for i, (r, angle) in enumerate(spiral):
            hit = trees[part == ROTOR].ray_cast(starts[i % len(starts)], side_ * (r * math.cos(angle)) + up * (r * math.sin(angle)) + normal * math.sqrt(1 - r * r), reach)
            if hit[0] is not None:
                shade += (1 - hit[3] / reach) ** 1.5
        return 1 - 0.85 * shade / RAYS         # nothing is ever black out of doors
    return light


def packed(name, tris, hub, axis):
    """A model as the file holds it: its line in the table, its vertices, its triangles."""
    faces = [(p[1] - p[0]).cross(p[2] - p[0]) for p, *_ in tris]      # as long as the face is large: what a corner weighs its faces with
    near = {}
    for face, (points, *_, piece, _) in zip(faces, tris):
        for p in points:
            near.setdefault((piece, *(round(c, 4) for c in p)), []).append(face)
    light, size = baked(tris, name not in FLYING), max(abs(c) for t in tris for p in t[0] for c in p)
    vertices, order, sums = {}, [], []
    for face, (points, normals, part, colours, crease, piece, _) in zip(faces, tris):
        own, centre = face.normalized(), sum(points, Vector()) / 3
        for p, given, colour in zip(points, normals, colours):
            true = sum((f for f in near[(piece, *(round(c, 4) for c in p))] if given or f.normalized().dot(own) > math.cos(math.radians(crease))), Vector()).normalized()
            normal = given or true
            key = (*(round(c / size * 32767) for c in p), part, *(round(c * 127) for c in normal), 0, *colour)
            order.append(vertices.setdefault(key, len(vertices)))
            if order[-1] == len(sums):
                sums.append((p, true, [], part))
            sums[order[-1]][2].append(centre)
    open_ = [light(*corner) for corner in sums]      # a bent normal shines, the true one is shaded
    if name in CLOUDS:           # the map darkens a cloud by a quarter at most: its folds take all of it
        open_ = [max(0, 1 - (1 - o) / 0.35) for o in open_]
    held = [p for t in tris for p in t[0] if name not in HOUSES or t[2] == WALL]
    wide, deep, height = max(abs(p.x) for p in held), max(abs(p.y) for p in held), max(p.z for t in tris for p in t[0])
    table = struct.pack("<12s2H7fI", name.encode(), len(vertices), len(tris), size, height, wide, deep, *hub, axis)
    print(f"{name:11}{len(tris):5}{len(vertices):6}{height:9.2f}{wide:8.2f}{deep:8.2f}   {', '.join(f'{c:.2f}' for c in hub) if axis else '-'}")
    assert len(tris) <= LIMITS[name], name
    return table, b"".join(struct.pack("<3hH4b4B", *key, round(255 * o)) for key, o in zip(vertices, open_)), struct.pack(f"<{len(order)}H", *order)


def main():
    out, models = Path(sys.argv[sys.argv.index("--") + 1]), []
    print("name       tris  vert   height    wide    deep   hub")
    for name in LIMITS:
        pieces.clear()
        if name in CLOUDS:
            cloud(name)
            turns = None
        else:
            turns = globals()[name]()
        models.append(packed(name, pieces, *(turns or ((0, 0, 0), 0))))
    data = struct.pack("<6s3H", b"BMLSCN", 1, len(models), 0) + b"".join(b"".join(column) for column in zip(*models))
    small = zlib.compress(data, 9)
    print(f"{len(models)} models, {len(data)} bytes, {len(small)} deflated")
    assert len(small) <= LIMIT_BYTES
    out.write_bytes(small)


if __name__ == "__main__":
    main()
