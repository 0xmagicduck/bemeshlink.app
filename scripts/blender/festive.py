"""What the 3D map puts out on the feasts of the year (frontend/src/lib/engines/living.js): trees, sleigh, eggs, pumpkins, Saint
Nicholas and the flag, modelled from nothing with the tools of scenery.py, with the joints of movers.py, whose docstring gives the
format of the file. The same file comes out of every run:

    blender --background --factory-startup --python scripts/blender/festive.py -- meshinsight/web/vendor/festive-1.bin

Sizes are those of monuments, for things a few dozen pixels tall. What stands looks south, at the reader of the map, except Saint
Nicholas, who rides east; what flies (FLYING) has its origin in its middle and goes north. The fir is STILL, not NEEDLE: its lights
would stay behind when the wind bends it.

Joints that must keep time together have one rate: an instance shifts every joint by the same share of its own turn, so two rates
would meet differently on each. A cloth (the flag, the cape of the witch) is a row of SWINGs that lag one after the other rather than
a RIPPLE, which does not turn the normals: the light would stand still on a moving wave. The flag and the legs of the horse are
modelled halfway through their movement, and take their shape once they play."""
import math
import sys
from pathlib import Path

from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from movers import HOP, LAMP, RIPPLE, glide, joint, on, tube, written      # noqa: E402
from scenery import BEACON, GREEN, RED, STILL, add, ball, beam, blend, box, lathe, loft, pieces, puff      # noqa: E402

FLYING = "sleigh", "bell", "witch", "bats"
LIMITS = {"xmastree": 700, "snowman": 500, "gift": 500, "sleigh": 1600, "egg": 500, "rabbit": 500, "bell": 500, "pumpkin": 500, "ghost": 500, "witch": 530, "bats": 500, "nicolas": 1400, "flag": 500}
GOLD, SNOW, SKIN, COAL = "e2b04a", "f4f6f8", "e8bd9c", "34363c"


# ---- tools scenery.py does not have

def at(x=0.0, y=0.0, z=0.0, turn=0.0, axis="Z", size=1.0):
    return Matrix.Translation((x, y, z)) @ Matrix.Rotation(math.radians(turn), 4, axis) @ Matrix.Scale(size, 4)


def stamp(first, place):
    """The pieces made since the first are carried to a place; their joints must be there already."""
    turn = place.to_quaternion()
    pieces[first:] = [([place @ p for p in corners], [n if n is None else turn @ n for n in normals], *rest) for corners, normals, *rest in pieces[first:]]


def follow(first, number):
    """The pieces made since the first that do not move yet follow a joint, or the one that a function of the corner gives."""
    more = on(number, 0)
    pieces[first:] = [(corners, normals, part + more * (part < 32), *rest) for corners, normals, part, *rest in pieces[first:]]


def cloth(grid, colour, thick=0.08, place=Matrix(), back=None, sides=(1, -1)):
    """A thin thing over rows of as many points, seen from both sides unless told which: from +1 when z = along a row x from row to row."""
    n, points = len(grid[0]), [Vector(p) for row in grid for p in row]
    faces = [(i * n + k, i * n + k + 1, (i + 1) * n + k + 1, (i + 1) * n + k) for i in range(len(grid) - 1) for k in range(n - 1)]
    out = [Vector() for _ in points]
    for a, b, c, d in faces:
        face = (points[c] - points[a]).cross(points[d] - points[b])
        for i in (a, b, c, d):
            out[i] += face
    out = [v.normalized() for v in out]
    turn = place.to_quaternion()
    for s in sides:
        add([p + s * v * thick / 2 for p, v in zip(points, out)], [(f[0], *f[:0:-1]) if s < 0 else f for f in faces], STILL, colour if s > 0 else back or colour, place, normals=[turn @ (s * v) for v in out])


def skin(rings, colours, crease=50):
    """A skin over rings whose every length has its colour; the rings run counter-clockwise around the way they follow."""
    n = len(rings[0])
    for colour in dict.fromkeys(colours):
        add([p for ring in rings for p in ring], [(i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k) for i in range(len(rings) - 1) for k in range(n) if colours[k] == colour],
            STILL, colour, crease=crease)


def beads(path):
    """Balls along a path of (x, y, z, radius), near enough to melt into a limb."""
    out = [tuple(path[0])]
    for a, b in zip(path, path[1:]):
        steps = max(1, math.ceil((Vector(b[:3]) - Vector(a[:3])).length / (0.5 * (a[3] + b[3]))))
        out += [tuple(p + (q - p) * i / steps for p, q in zip(a, b)) for i in range(1, steps + 1)]
    return out


def bow(place, wide, colour, tails=True, loops=2):
    """A bow whose loops spread along x, its knot at the origin."""
    for k in range(loops):
        turn = place @ Matrix.Rotation(k * math.tau / loops, 4, "Z")
        side = [(0.05, 0.02), (0.55, 0.4), (0.92, 0.42), (1, 0.18), (0.6, 0), (0.05, -0.04)]
        cloth([[(x * wide, s * wide * (0.12 + 0.12 * x), z * wide) for s in (-1, 1)] for x, z in side], colour, place=turn, thick=0.05 * wide)
    for s in (-1, 1) if tails else ():
        cloth([[(s * x * wide + w * 0.12 * wide, -y * wide, z * wide) for w in (-1, 1)] for x, y, z in ((0.05, 0.1, 0), (0.25, 0.35, -0.12), (0.36, 0.5, -0.55))], colour, place=place, thick=0.05 * wide)
    first = len(pieces)
    ball((0, 0, 0), (0.17 * wide, 0.17 * wide, 0.15 * wide), 7, STILL, colour)
    stamp(first, place)


# ---- winter

def xmastree():
    n = 16
    beam((0, 0, 0), (0, 0, 2.6), 0.75, STILL, "6e523c", 7, 0.6)
    tiers = (1.9, 7.6, 5.0), (5.1, 10.4, 3.9), (8.1, 12.7, 2.85), (10.7, 14.4, 1.9)
    for i, (low, high, r) in enumerate(tiers):
        def branch(k, t, lift=0.0):
            """On the branches of the tier, from their tips (0) to the trunk (1)."""
            tip, a = k % 2, (k + i * 0.9) / n * math.tau
            out = (r if tip else r * 0.8) * (1 - t) ** 1.4 + lift
            return Vector((out * math.cos(a), out * math.sin(a), low + (high - low) * t + (-0.45 if tip else 0.1) * (1 - t) + lift))
        loft([[branch(k, t) for k in range(n)] for t in (0, 0.36, 1)], STILL, lambda p, c: blend("5b8a62", "33604a", (p.z - low) / (high - low) * 1.7))
        loft([[branch(k, (0.17 if k % 2 else 0.4) if not t else t, 0.14) for k in range(n)] for t in (0, 0.62)], STILL, SNOW)
        if i < 3:
            cloth([[branch(k, 0.02 if k % 2 else 0.05, 0.12) - Vector((0, 0, d + (0 if k % 2 else 0.35))) for k in range(n + 1)] for d in (0, 0.32)], "e6bd62", sides=(-1,))
        many = (5, 4, 3, 0)[i]
        for j in range(many):
            k = 1 + 2 * round(j * 8 / many)
            p = branch(k, 0.0, 0.1)
            ball(p - Vector((0, 0, 0.6)), (0.62, 0.62, 0.62), 12, *((RED, "c8453f"), (GREEN, "bfe3c8"), (BEACON, "e7b64c"))[(j + i) % 3])
    rim = [((1.5 if k % 2 == 0 else 0.62) * math.sin(k * math.pi / 5), 0, 14.5 + (1.5 if k % 2 == 0 else 0.62) * math.cos(k * math.pi / 5)) for k in range(10)]
    add([*rim, (0, -0.45, 14.5), (0, 0.45, 14.5)], [f for k in range(10) for f in ((k, (k + 1) % 10, 10), ((k + 1) % 10, k, 11))], on(joint((0, 0, 0), (0, 0, 0.7), 0.2), LAMP), "f2c14b", crease=20, solid=True)


def snowman():
    red, green = "b8443f", "47705c"
    shade = lambda p, c: blend("dfe7f0", "fbfcfd", p.z / 3)      # noqa: E731
    ball((0, 0, 1.4), (1.72, 1.72, 1.55), 46, STILL, shade)
    ball((0, 0, 3.2), (1.2, 1.2, 1.1), 36, STILL, shade)
    first = len(pieces)
    ball((0, 0, 4.5), (0.86, 0.86, 0.84), 30, STILL, shade)
    for s in (-1, 1):
        ball((s * 0.32, -0.78, 4.74), (0.13, 0.09, 0.15), 6, STILL, COAL)
    tube([(0, -0.78, 4.5, 0.2), (0, -1.65, 4.42, 0)], 6, STILL, "dd8038", ends=(0, 0))
    hat = at(0.04, 0.06, 5.12, -7, "Y")
    lathe((0, 0, 0), [(1.1, 0), (1.12, 0.1), (0.66, 0.13)], 13, STILL, COAL, hat, crease=50)
    lathe((0, 0, 0), [(0.7, 0.12), (0.69, 0.36)], 13, STILL, red, hat)
    lathe((0, 0, 0), [(0.67, 0.3), (0.73, 0.88), (0, 0.9)], 13, STILL, "3d4047", hat, crease=50)
    follow(first, joint((0, 0, 3.8), (0.02, 0.09, 0), 0.3))
    for s in (-1, 1):
        first = len(pieces)
        tube([(s * 1.05, -0.1, 3.45, 0.1), (s * 1.8, -0.35, 4.05, 0.08), (s * 2.3, -0.5, 4.7, 0.05)], 3, STILL, "6b4f3a")
        tube([(s * 1.8, -0.35, 4.05, 0.07), (s * 2.35, -0.45, 4.15, 0.04)], 3, STILL, "6b4f3a", ends=(0, 1))
    follow(first, joint((1.05, -0.1, 3.45), (0, 0.3, 0), 0.9))         # the last arm waves
    for z, y in ((3.55, -1.17), (2.95, -1.24)):
        ball((-0.1, y, z), (0.15, 0.09, 0.15), 6, STILL, COAL)
    lathe((0, 0, 0), [(1.0, 3.6), (1.17, 3.8), (1.08, 4.02), (0.74, 4.16)], 13, STILL, red)
    # the scarf's tail: a red cloth that ends in green
    tail = [[(0.62 + w + 0.12 * (3.95 - z), y, z) for w in (-0.24, 0.24)] for y, z in ((-0.95, 3.95), (-1.2, 3.35), (-1.2, 2.95), (-1.28, 2.6))]
    cloth(tail[:3], red, thick=0.12)
    cloth(tail[2:], green, thick=0.12)


def gift():
    def parcel(z, half, high, turn, paper, lid, ribbon, spots=None, lifts=0):
        place, cut = at(0, 0, z, turn), 0.12 * half
        ring = lambda h, up: [(sx * (h - cut * a), sy * (h - cut * (1 - a)), up) for sx, sy, a in ((1, -1, 0), (1, 1, 0), (1, 1, 1), (-1, 1, 1), (-1, 1, 0), (-1, -1, 0), (-1, -1, 1), (1, -1, 1))]      # noqa: E731
        shut, over = high * 0.68, half * 1.05
        loft([ring(half, 0), ring(half, shut)], STILL, paper, place, 60)
        loft([ring(over, shut), ring(over, high - cut * 0.6), ring(over - cut * 0.6, high)], on(lifts), lid, place, 60, (0, 1))
        if lifts:
            add(ring(half, shut), [tuple(range(8))], STILL, "7d6a55", place)
        w = half * 0.17
        for k in range(4):
            way = place @ Matrix.Rotation(k * math.pi / 2, 4, "Z")
            for d, low, up, part in ((half, 0, shut, STILL), (over, shut, high, on(lifts))):
                add([(-w, -d - 0.05, low), (w, -d - 0.05, low), (w, -d - 0.05, up + 0.05 * (up == high)), (-w, -d - 0.05, up + 0.05 * (up == high))], [(0, 1, 2, 3)], part, ribbon, way)
            add([(-w, -over - 0.05, high + 0.05), (w, -over - 0.05, high + 0.05), (w, 0, high + 0.05), (-w, 0, high + 0.05)], [(0, 1, 2, 3)], on(lifts), ribbon, way)
            for u, v in ((-0.7, 0.25), (-0.4, 0.6), (0.4, 0.3), (0.72, 0.68)) if spots else ():
                r, x, y = 0.11 * half, u * half, v * shut
                add([(x, -half - 0.03, y - r), (x + r, -half - 0.03, y), (x, -half - 0.03, y + r), (x - r, -half - 0.03, y)], [(0, 1, 2, 3)], STILL, spots, way)
        return z + high
    top = parcel(0, 2.15, 1.95, 8, "b5474a", "c25552", "f1e4c8", "e9b9a8")
    top = parcel(top, 1.5, 1.3, -14, "3f7470", "4d8782", GOLD, "7fb0a4")
    # the lid of the smallest jumps, and tilts one way as it goes up and the other as it comes down
    lid = joint((0, 0, top + 0.6), (0.06, 0.05, 0), 0.8, hangs=joint((0, 0, 0), (0, 0, 0.3), 0.8, kind=HOP))
    top, first = parcel(top, 0.95, 0.85, 20, "efe2c6", "f6ecd6", "b8443f", lifts=lid), len(pieces)
    bow(at(0, 0, top + 0.18, 20), 1.15, "c25552", loops=4, tails=False)
    follow(first, lid)


# ---- the sleigh

def reindeer(place, phase):
    """One that gallops north, its body in the middle; without its collar and nose. It rocks from its hind legs to its
    fore ones as they open and close; what else it wears follows the joint of its body, which is given back."""
    body = joint(place @ Vector((0, -1.3, 0)), (0.09, 0, 0), 1.9, phase + 0.25)
    front, hind = (joint(place @ Vector((0, *hip)), (a, 0, 0), 1.9, phase, hangs=body) for hip, a in (((0.95, -0.2), 0.6), ((-1.35, -0.1), -0.55)))
    fur = lambda p, c: blend(blend("7a553b", "9a7150", (p.z + 0.7) / 1.4), "e4d3b8", 1.6 * (1 - abs(p.y - 1.55) / 0.75) if p.z < 1.5 else 0)      # noqa: E731
    puff(beads([(0, -1.3, 0.1, 0.74), (0, -0.3, 0, 0.7), (0, 0.8, 0.12, 0.8), (0, 1.5, 0.85, 0.5), (0, 1.85, 1.45, 0.42), (0, 2.15, 1.8, 0.43), (0, 2.65, 1.62, 0.29), (0, 2.95, 1.52, 0.25)]) + [(0, -2.05, 0.5, 0.24)], 112, STILL, fur, 0.18, even=0)
    hoof = "4a382c"
    for s, reach in ((-1, 0.25), (1, -0.25)):
        for leg, path in ((front, ((s * 0.38, 0.95, -0.2, 0.34), (s * 0.42, 1.75 + reach, -0.85, 0.2), (s * 0.42, 1.55 + reach * 2, -1.95, 0.13))), (hind, ((s * 0.4, -1.35, -0.1, 0.42), (s * 0.44, -2.05 + reach, -0.95, 0.2), (s * 0.44, -3.0 + reach, -1.6, 0.13)))):
            tube(path, 4, on(leg), lambda p, c, low=path[2][2]: blend(hoof, "8a6245", (p.z - low - 0.1) * 1.4), ends=(0, 1))
        horn = "e0cba6"
        tube([(s * 0.2, 2.05, 2.1, 0.15), (s * 0.8, 1.65, 2.85, 0.14), (s * 1.0, 1.95, 3.75, 0.05)], 3, STILL, horn, ends=(0, 0))
        tube([(s * 0.45, 1.88, 2.4, 0.14), (s * 0.5, 2.6, 3.05, 0)], 3, STILL, horn, ends=(0, 0))
        tube([(s * 0.8, 1.65, 2.85, 0.14), (s * 1.3, 1.25, 3.4, 0)], 3, STILL, horn, ends=(0, 0))
        tube([(s * 0.3, 1.95, 1.95, 0.13), (s * 0.85, 1.8, 2.0, 0)], 3, STILL, "8a6245", ends=(0, 0), flat=0.6)
    return body


def sleigh():
    red, dark, wood = "b23b37", "6b2a2a", "9b744e"
    rock, bodies = joint((0, -5, -1), (0.035, 0.05, 0), 0.8), []
    for i, (x, y, z) in enumerate(((-1.75, 9.6, 0.35), (1.75, 8.4, 0.1), (-1.75, 2.9, -0.1), (1.75, 1.9, 0))):
        first = len(pieces)
        bodies.append(reindeer(at(x, y, z), (0, 0.12, 0.45, 0.6)[i]))
        stamp(first, at(x, y, z))
        ball((x, y + 3.2, z + 1.56), (0.24, 0.22, 0.22) if i == 0 else (0.15, 0.14, 0.13), 7, RED if i == 0 else STILL, "e0473c" if i == 0 else COAL)
        lathe((x, y + 1.22, z + 0.5), [(0.98, -0.14), (0.92, 0.16)], 8, STILL, "b8443f", Matrix.Rotation(math.radians(-48), 4, "X"))
        follow(first, bodies[i])
    # the tub: its ring runs over the outside from one gunwale to the other, and back inside
    tub, floor = [], -0.9
    for i, (y, w, low, top) in enumerate(((-12.9, 1.35, -0.4, 2.5), (-12.0, 1.62, -1.35, 2.15), (-10.6, 1.8, -1.65, 1.2), (-8.9, 1.85, -1.7, 0.35), (-7.2, 1.78, -1.7, 0.2), (-5.9, 1.55, -1.5, 0.75), (-4.9, 1.2, -0.75, 1.75))):
        half, inner = (low + top) / 2, top - 0.05 if i in (0, 6) else floor
        tub.append([Vector(p) for p in ((w, y, top), (w * 1.07, y, half), (w * 0.8, y, low), (-w * 0.8, y, low), (-w * 1.07, y, half), (-w, y, top), (-w + 0.28, y, top), (-w * 0.72, y, inner), (w * 0.72, y, inner), (w - 0.28, y, top))])
    skin(tub, [red, red, dark, red, red, GOLD, dark, dark, dark, GOLD])
    for ring, order in ((tub[0], -1), (tub[-1], 1)):
        add(ring, [(0, 1, 2, 3, 4, 5)[::order]], STILL, red, crease=20)
    for s in (-1, 1):
        tube([(s * 1.4, y, z, 0.13) for y, z in ((-13, -2.2), (-12.3, -2.6), (-6, -2.6), (-4.6, -2.2), (-3.9, -1.3), (-4.2, -0.5), (-4.75, -0.75))], 3, STILL, GOLD, up=(1, 0, 0))
        for y in (-11.2, -6.6):
            beam((s * 1.4, y, -2.6), (s * 1.3, y, -1.5), 0.12, STILL, GOLD)
        lead, rear = bodies[s > 0::2]
        tube([(s * 0.9, -5.0, 0.4, 0.07), (s * 1.35, 2.4, 0.95, 0.07), (s * 1.6, 9.5, 1.2, 0.07)], 3, on(lambda p, lead=lead, rear=rear: lead if p.y > 6 else rear if p.y > 0 else rock), "8a4a35", ends=(0, 0))
    # Santa on the bench
    puff([(0, -8.6, -0.1, 1.1), (0, -8.65, 0.8, 0.98), (0, -8.7, 1.5, 0.7), (0.65, -8.6, 1.35, 0.42), (-0.65, -8.6, 1.35, 0.42)], 58, STILL, "c4403c", 0.2)
    for s in (-1, 1):
        tube([(s * 0.85, -8.55, 1.3, 0.38), (s * 1.0, -7.7, 0.75, 0.32), (s * 0.7, -7.0, 0.95, 0.27)], 5, STILL, "c4403c")
        ball((s * 0.68, -6.85, 1.0), (0.3, 0.34, 0.3), 7, STILL, SNOW)
    ball((0, -8.5, 2.35), (0.6, 0.6, 0.62), 14, STILL, SKIN)
    ball((0, -8.1, 1.85), (0.62, 0.42, 0.68), 14, STILL, SNOW)
    lathe((0, -8.58, 2.62), [(0.68, -0.14), (0.74, 0.12)], 9, STILL, SNOW, ends=(0, 1))
    tube([(0, -8.6, 2.7, 0.62), (0.05, -8.85, 3.3, 0.4), (0.2, -9.45, 3.5, 0.18)], 7, STILL, "c4403c", ends=(0, 0), up=(0, 1, 0))
    ball((0.24, -9.65, 3.45), (0.27, 0.27, 0.27), 7, STILL, SNOW)
    # the sack behind him
    puff([(0, -11.1, 0.3, 1.25), (0, -11.15, 1.4, 1.15), (0.1, -11.2, 2.4, 0.75)], 50, STILL, lambda p, c: blend("86603f", "b48d62", (p.z + 0.5) / 3), 0.25)
    for x, y, z, half, turn, colour in ((-0.45, -11.0, 2.6, 0.42, 20, "3f7470"), (0.5, -11.3, 2.7, 0.38, -25, "e9d9b4")):
        box((x, y, z), (2 * half, 2 * half, 2 * half), STILL, colour, turn=Matrix.Rotation(math.radians(turn), 4, "Y") @ Matrix.Rotation(math.radians(turn), 4, "Z"))
    beam((-1.05, -10.7, 0.6), (-1.25, -10.6, 3.2), 0.1, STILL, wood)
    follow(0, rock)


# ---- spring

def egg():
    n, half, tall = 22, 2.3, 6.0
    pink, cream, mint, gold, lilac = "dd97a1", "f5ead3", "94bdb2", "ebc672", "ad9fc9"

    def shell(a, t, lift=0.0):
        """A point of the egg, from its foot (0) to its top (pi), and what it looks at."""
        z = -math.cos(t)
        r = half * math.sin(t) * (1 - 0.17 * z)
        p = Vector((r * math.cos(a), r * math.sin(a), tall / 2 * (1 + z)))
        out = Vector((math.cos(a) * math.sin(t) / half, math.sin(a) * math.sin(t) / half, z / (tall / 2) + 0.06)).normalized()
        return p + out * lift, out
    turns = [0.34, 0.72, 1.06, 1.34, 1.58, 1.86, 2.13, 2.4, 2.72]
    grid = [[shell((k + 0.5 * (i % 2)) / n * math.tau, t) for k in range(n)] for i, t in enumerate(turns)]
    # rows of triangles that point up and down: a plain band when the two have one colour, a zigzag when they have not
    for i, inks in enumerate(((pink, pink), (cream, cream), (lilac, cream), (cream, lilac), (mint, mint), (gold, cream), (cream, pink), (pink, pink))):
        points, odd = grid[i] + grid[i + 1], i % 2
        for ink, faces in zip(inks, ([(k, (k + 1) % n, n + (k + odd) % n) for k in range(n)], [(n + (k + odd) % n, (k + 1) % n, n + (k + odd + 1) % n) for k in range(n)])):
            add([p for p, _ in points], faces, STILL, ink, normals=[v for _, v in points])
    tip, up = shell(0, math.pi)
    add([p for p, _ in grid[-1]] + [tip], [(k, (k + 1) % n, n) for k in range(n)], STILL, cream, normals=[v for _, v in grid[-1]] + [up])
    for t, r, many, ink in ((1.72, 0.3, 11, cream), (0.89, 0.26, 9, mint)):
        for j in range(many):
            a, wide = (j + 0.25) / many * math.tau, half * math.sin(t) * (1 + 0.17 * math.cos(t))
            dots = [shell(a + r * math.cos(b) / wide, t + r * math.sin(b) / 2.9, 0.05) for b in (q * math.tau / 6 for q in range(6))]
            add([p for p, _ in dots], [tuple(range(6))], STILL, ink, normals=[v for _, v in dots])
    follow(0, joint((0, 0, 0), (0.03, 0.11, 0), 0.5))


def rabbit():
    dark, milk = "74472f", "a8744d"
    cocoa = lambda p, c: blend(dark, milk, p.z / 5.5)      # noqa: E731
    # its nose goes up first, and comes down first
    jump = joint((0, 0.5, 0.5), (-0.07, 0, 0), 1.1, hangs=joint((0, 0, 0), (0, 0, 0.45), 1.1, kind=HOP))
    ball((0, 0.35, 2.15), (1.3, 1.25, 1.95), 36, STILL, lambda p, c: blend(cocoa(p, c), "c99a70", (-p.y - 0.3) * 1.1))
    for s in (-1, 1):
        ball((s * 1.0, 0.3, 1.15), (0.72, 1.3, 1.12), 18, STILL, cocoa)
        ball((s * 1.0, -1.15, 0.36), (0.42, 0.85, 0.35), 12, STILL, milk)
        tube([(s * 0.95, -0.45, 3.0, 0.36), (s * 0.85, -1.35, 2.35, 0.33), (s * 0.35, -1.75, 2.45, 0.27)], 5, STILL, milk, ends=(0, 1))
        first = len(pieces)
        tube([(s * 0.36, -0.2, 5.2, 0.28), (s * 0.55, -0.1, 5.85, 0.46), (s * 0.72, 0.05, 6.5, 0.38), (s * 0.8, 0.15, 7.0, 0.05)], 6, STILL, cocoa, ends=(0, 0), flat=0.45, up=(0, 1, 0))
        cloth([[(s * x + w, y, z) for w in (-r, r)] for x, y, z, r in ((0.45, -0.38, 5.45, 0.16), (0.56, -0.36, 5.9, 0.24), (0.72, -0.16, 6.55, 0.12))], "dba98a", sides=(1,))
        follow(first, joint((s * 0.36, -0.2, 5.1), (0.12, s * 0.1, 0), 1.5 + 0.3 * s, hangs=jump))
        ball((s * 0.52, -1.14, 4.8), (0.17, 0.14, 0.21), 6, STILL, "3a2a22")
    ball((0, -0.35, 4.5), (1.03, 1.0, 0.95), 32, STILL, cocoa)
    ball((0, -1.15, 4.25), (0.56, 0.42, 0.42), 14, STILL, "c08c62")
    ball((0, -1.58, 4.42), (0.18, 0.1, 0.13), 6, STILL, "dd97a1")
    ball((0, 1.8, 0.95), (0.52, 0.5, 0.5), 12, STILL, "c99a70")
    lathe((0, -0.02, 3.52), [(1.12, -0.2), (1.06, 0.2)], 11, STILL, "dd97a1", Matrix.Rotation(math.radians(12), 4, "X"))
    bow(at(0, -1.12, 3.35, 60, "X"), 1.15, "dd97a1", tails=False)
    follow(0, jump)


def bell():
    n, tilt = 14, Matrix.Rotation(math.radians(16), 4, "X")
    dark, beat = "b9822f", 0.9
    # it falls while its wings rise, swings from its crown, and its clapper after it
    body = glide((0, 0, -0.2), beat)
    peal = joint(tilt @ Vector((0, 0, 2)), (0.16, 0, 0), 0.5, hangs=body)
    clapper = joint(tilt @ Vector((0, 0, 0.4)), (0.17, 0, 0), 0.5, -0.14, hangs=peal)
    profile = [(2.6, -2.7), (2.62, -2.35), (2.05, -1.6), (1.7, -0.5), (1.5, 0.7), (1.05, 1.6), (0, 1.95)]
    loft([[(r * math.cos((k + 0.5) / n * math.tau), r * math.sin((k + 0.5) / n * math.tau), z) for k in range(n)] for r, z in profile[1:]], STILL, lambda p, c: blend("d29a3a", "f0cc78", ((tilt.inverted() @ p).z + 2) / 3.4), tilt)
    lathe((0, 0, 0), profile[:2], n, STILL, dark, tilt)
    ball(tilt @ Vector((0, 0, -2.85)), (0.62, 0.62, 0.6), 10, on(clapper), dark)
    bow(at(0, 0, 2.1) @ tilt, 1.6, "c25552")
    follow(0, peal)

    def feathers(s, tip, long, many, lift, colour, sides):
        """A row of feathers side by side: they lie back at the root and point outwards at the tip of the wing."""
        front, back = [], []
        for u, short in [((j + d) / many, d) for j in range(many) for d in (0, 0.3, 0.72)] + [(1, 0)]:
            root, a = Vector((1.1 + (tip - 1.1) * 0.8 * u, 0.7 + 0.9 * math.sin(u * 2.2) - 0.5 * u, 0.5 + 1.5 * u ** 1.3 + lift)), 1.15 * u ** 1.5
            reach = long * (0.8 + 0.3 * math.sin(u * 3)) * (1 if short else 0.8)
            front.append(Vector((s * root.x, root.y, root.z)))
            back.append(Vector((s * (root.x + reach * math.sin(a)), root.y - reach * math.cos(a), root.z + 0.35 * reach * a - 0.18 * reach * (1 - u))))
        cloth([front, [p.lerp(q, 0.5) + Vector((0, 0, 0.16)) for p, q in zip(front, back)], back][::-s], colour, thick=0.1, sides=sides, back="c9d0dd")
    for s in (-1, 1):
        first, inner = len(pieces), joint((s * 1.1, 0, 0.7), (0, -s * 0.42, 0), beat, hangs=body)
        outer = joint((s * 3, 0, 1.2), (0, -s * 0.4, 0), beat, -0.14, hangs=inner)
        feathers(s, 5.4, 2.8, 4, 0, "e9edf3", (1, -1))
        feathers(s, 4.4, 1.35, 3, 0.2, "fcfcfb", (1,))
        follow(first, lambda p, inner=inner, outer=outer: outer if abs(p.x) > 3 else inner)


# ---- autumn

def pumpkin():
    ribs, orange, deep = 9, "e08a3a", "b45a26"
    n = 3 * ribs

    def rind(a, t):
        """A point of the skin: the angle around, from the south; the height, from the foot (-pi / 2) to the stalk."""
        front = abs((a + math.pi) % math.tau - math.pi)
        fold = abs(((a / math.tau * ribs) % 1) - 0.5) * 2 * min(1, (front / 0.8) ** 3)         # 1 in a furrow, 0 on the back of a rib: none where the face is cut
        r = 3.35 * math.cos(t) ** 0.72 * (1 - 0.13 * fold ** 2.2)
        return Vector((r * math.sin(a), -r * math.cos(a), 2.35 + 2.45 * math.sin(t) - 0.75 * max(0, math.sin(t)) ** 9))
    heights = (-1.05, -0.55, -0.1, 0.32, 0.72, 1.05, 1.34)
    angles = [(i + (0, 0.27, 0.73)[k]) / ribs * math.tau for i in range(ribs) for k in range(3)]
    loft([[rind(a, t) for a in angles] for t in heights] + [[(0, 0, 4.0)] * n], STILL, lambda p, c: blend(deep, orange, (math.hypot(p.x, p.y) / max(0.3, rind(0.5 / ribs * math.tau, math.asin(max(-1, min(1, (p.z - 2.35) / 2.45)))).to_2d().length) - 0.86) / 0.12))

    def carve(*cuts):
        """A hole that lets the light out, as (x, top, bottom) from west to east, over a wider one: the flesh it goes through."""
        n, middle = len(cuts), (cuts[0][0] + cuts[-1][0]) / 2
        for more, lift, part, ink in ((0.15, 0.13, STILL, "54280f"), (0, 0.2, LAMP, "ffa51e")):
            points = []
            for end, way in ((1, 1), (2, -1)):
                for cut in cuts:
                    x, z = cut[0] + more * (cut[0] - middle) / (cuts[-1][0] - middle), cut[end] + way * more
                    p = rind(x / 3.2, math.asin((z - 2.35) / 2.45))
                    points.append(p + Vector((p.x, p.y, 0)).normalized() * lift)
            add(points, [(k, n + k, n + k + 1, k + 1) for k in range(n - 1)], part, ink, crease=80)
    carve((-1.65, 3.25, 3.15), (-1.05, 4.05, 2.98), (-0.42, 3.2, 3.12))
    carve((0.42, 3.2, 3.12), (1.05, 4.05, 2.98), (1.65, 3.25, 3.15))
    carve((-0.27, 2.62, 2.6), (0, 2.95, 2.6), (0.27, 2.62, 2.6))
    carve((-1.95, 2.55, 2.45), (-1.35, 2.25, 1.75), (-0.75, 2.1, 1.45), (-0.75, 1.8, 1.45), (-0.25, 1.78, 1.35), (-0.25, 2.05, 1.35), (0.25, 2.05, 1.35), (0.25, 2.05, 1.62), (0.75, 2.1, 1.7), (0.75, 2.1, 1.45), (1.35, 2.25, 1.75), (1.95, 2.55, 2.45))
    tube([(0, 0, 3.8, 0.75), (0.02, 0, 4.4, 0.42), (0.15, 0.05, 5.1, 0.33), (0.5, 0.1, 5.75, 0.36)], 6, STILL, lambda p, c: blend("5f7044", "8f9a5e", (p.z - 4) / 2), up=(0, 1, 0))
    cloth([[(x, y + w * r, 4.35 + z) for w in (-1, 0, 1)] for x, y, r, z in ((-0.3, -0.2, 0.05, 0), (-0.8, -0.3, 0.6, 0.28), (-1.4, -0.4, 0.8, 0.32), (-2.0, -0.45, 0.6, 0.1), (-2.65, -0.5, 0.03, -0.35))], "6f8a4e", thick=0.06)


def ghost():
    n, rings = 24, []
    # its hem follows its skirt, and a wave runs through it
    body = glide((0, 0, 0.3), 0.35)
    skirt = joint((0, 0, 6), (0.05, -0.04, 0), 0.5, hangs=body)
    hem = joint((-5, -4, 1), (0, 0, 0.035), 0.8, kind=RIPPLE, hangs=skirt, waves=0.2)
    for z, r, wave in ((8, 0, 0), (7.75, 0.85, 0), (7.0, 1.55, 0), (5.8, 1.9, 0), (4.4, 2.0, 0.05), (2.9, 2.2, 0.16), (1.35, 2.75, 0.3)):
        drift = max(0, (6.5 - z) / 5.5) ** 2          # it hangs in the air, and its hem trails behind
        rings.append([(r * (1 - wave * 0.6 * math.cos(8 * a)) * math.cos(a) + 0.8 * drift, r * (1 - wave * 0.6 * math.cos(8 * a)) * math.sin(a) + 1.0 * drift, z + wave * 1.3 * math.cos(8 * a) + 0.3 * drift * math.sin(a))
                      for a in (k / n * math.tau for k in range(n))])
    veil = lambda p, c: blend("bcc6e2", "fafafc", p.z / 5)      # noqa: E731
    loft(rings, on(lambda p: hem if p.z < 2.3 else skirt if p.z < 5 else body), veil)
    for s in (-1, 1):
        arm = joint((s * 1.5, -0.5, 5.2), (0, 0.13, 0), 0.5, 0.2 * s, hangs=body)
        tube([(s * 1.5, -0.5, 5.2, 0.6), (s * 2.35, -1.0, 5.55, 0.52), (s * 2.95, -1.3, 6.2, 0.42), (s * 3.1, -1.35, 6.55, 0.15)], 7, on(arm), veil, ends=(0, 1))
        ball((s * 0.6, -1.5, 6.45), (0.32, 0.22, 0.5), 11, STILL, COAL)
        ball((s * 1.12, -1.48, 5.7), (0.32, 0.16, 0.2), 8, STILL, "eeb3b4")
    ball((0, -1.84, 5.55), (0.27, 0.16, 0.36), 10, STILL, "5a4a58")
    follow(0, body)


def witch():
    plum, light, green = "4a3f62", "70608f", "a3b777"
    ride = joint((0, 0, -1.6), (0.07, 0.03, 0), 0.6)
    tube([(0, -3.0, -1.9, 0.17), (0, 1.5, -1.6, 0.17), (0, 4.5, -1.35, 0.16), (0, 6, -0.95, 0.12)], 5, STILL, "8a5f3f", ends=(0, 1))
    tube([(0, -2.2, -1.85, 0.3), (0, -3.0, -1.92, 0.72), (0, -4.6, -2.05, 1.0), (0, -6, -2.2, 0.7)], 8, STILL, lambda p, c: blend("a87c42", "dfba76", (-p.y - 2.2) / 3), ends=(0, 1), flat=0.8)
    tube([(0, -2.55, -1.88, 0.5), (0, -2.9, -1.91, 0.74)], 8, STILL, "b8443f", ends=(0, 0), flat=0.86)
    cloak = lambda p, c: blend(plum, light, (p.z + 1.6) / 3.2)      # noqa: E731
    puff([(0, -0.7, -0.8, 1.05), (0, -0.45, 0.2, 0.88), (0, -0.1, 1.05, 0.66), (0.5, -0.05, 1.2, 0.34), (-0.5, -0.05, 1.2, 0.34), (0, -1.7, -1.1, 0.66), (0.45, 0.35, -1.15, 0.55), (-0.45, 0.35, -1.15, 0.55)], 76, STILL, cloak, 0.2)
    for s in (-1, 1):
        tube([(s * 0.5, 0.6, -1.3, 0.3), (s * 0.58, 1.15, -2.0, 0.22), (s * 0.58, 0.75, -2.95, 0.19)], 4, STILL, "d98a45", ends=(0, 0))
        tube([(s * 0.58, 0.6, -3.0, 0.3), (s * 0.58, 1.5, -3.05, 0.08)], 4, STILL, COAL)
        tube([(s * 0.62, 0, 1.2, 0.3), (s * 0.66, 0.95, 0.35, 0.34), (s * 0.3, 1.75, -0.95, 0.42)], 5, STILL, cloak, ends=(0, 0))
        ball((s * 0.2, 1.95, -1.4), (0.24, 0.26, 0.24), 6, STILL, green)
    ball((0, 0.42, 2.0), (0.68, 0.7, 0.72), 16, STILL, green)
    tube([(0, 1.0, 2.0, 0.2), (0, 1.8, 1.75, 0)], 4, STILL, green, ends=(0, 0))
    puff([(0, 0.05, 1.95, 0.72), (0, -0.4, 1.6, 0.6), (0, -0.85, 1.15, 0.38)], 24, STILL, "c8703c", 0.15)
    hat = at(0, 0.18, 2.5, 20, "X")
    lathe((0, 0, 0), [(1.42, -0.1), (1.45, 0.02), (0.7, 0.12)], 12, STILL, plum, hat, crease=60)
    tube([(0, 0.14, 2.6, 0.73), (0, -0.15, 3.35, 0.47), (0, -0.7, 4.0, 0.25), (0, -1.4, 4.1, 0)], 8, on(lambda p, tip=joint((0, -0.15, 3.4), (0.2, 0, 0.12), 0.6, -0.15, hangs=ride): tip if 0.8 * p.z - 0.6 * p.y > 3.2 else ride), light, ends=(0, 0), up=(0, 1, 0))
    lathe((0, 0, 0), [(0.76, 0.1), (0.68, 0.42)], 9, STILL, "d98a45", hat)
    # a wave runs down the cape: each of its rows turns about a point before it, which carries it and tilts it at once
    first, rows = len(pieces), ((-0.5, 1.5, 0.5), (-1, 1.3, 0.77), (-1.5, 1.04, 1.0), (-2.1, 0.9, 1.19), (-2.7, 0.83, 1.35), (-3.3, 0.68, 1.48), (-3.9, 0.45, 1.6))
    cloth([[(x * w, y, z - 0.25 * w * x * x + 0.12 * math.sin(3 * x + y)) for x in (-1, -0.33, 0.33, 1)] for y, z, w in rows], "6b3a50", back="8e4c66", thick=0.08)
    waves = [ride] + [joint((0, y + 0.18 * i, z), (0.4, 0, 0), 1.1, -0.16 * i, hangs=ride) for i, (y, z, _) in enumerate(rows) if i]
    follow(first, lambda p: waves[min(range(len(rows)), key=lambda i: abs(p.y - rows[i][0]))])
    follow(0, ride)


def bats():
    for i, (x, y, z, size, flap, turn) in enumerate(((0, 2.5, 1.4, 1.3, 0.5, 0), (-5.4, 0.7, 0.2, 1.1, -0.15, 14), (5.3, 1.4, -0.6, 1.15, 0.3, -12), (-3.0, -2.6, -1.2, 1.0, 0.65, 8), (3.7, -3.6, 0.7, 1.05, 0.05, -6))):
        first, place, rate = len(pieces), at(x, y, z, turn, size=size), (3.0, 3.7, 3.4, 4.4, 4.0)[i]
        body = glide((0.1, 0, 0.3), 0.5 + 0.07 * i, 0.3 * i)
        ball((0, -0.1, 0), (0.42, 0.75, 0.42), 14, STILL, "5b5078")
        ball((0, 0.68, 0.18), (0.4, 0.4, 0.38), 10, STILL, "6b5f8a")
        for s in (-1, 1):
            tube([(s * 0.2, 0.62, 0.42, 0.18), (s * 0.34, 0.6, 0.95, 0)], 3, STILL, "6b5f8a", ends=(0, 0))
            lamp = Vector((s * 0.17, 1.03, 0.3))
            add([lamp + Vector(p) for p in ((-0.09, 0.02, -0.07), (0.09, 0.02, -0.07), (0.07, -0.05, 0.1), (-0.07, -0.05, 0.1))], [(3, 2, 1, 0)], STILL, "f2cf6b")
            # the arm in front, and the skin that hangs between the fingers
            arm = len(pieces)
            edge = lambda x, y: (s * x, y, flap * (x - 0.13 * x * x) - 0.12 * max(0, -y))      # noqa: E731
            cloth([[edge(*p) for p in ((0.25, 0.4), (0.9, 0.55), (1.6, 0.95), (2.1, 0.85), (2.6, 0.55), (3.0, 0.15), (3.3, -0.35))],
                   [edge(*p) for p in ((0.2, -0.8), (0.75, -0.55), (1.3, -1.4), (1.8, -0.5), (2.35, -1.15), (2.75, -0.35), (3.3, -0.55))]][::-s], "7a6ea1", back="544a70", thick=0.07)
            follow(arm, joint(place @ Vector((s * 0.25, 0, 0)), place.to_quaternion() @ Vector((0, -s * 0.6, 0)), rate, 0.4 * i, hangs=body))
        follow(first, body)
        stamp(first, place)


# ---- Saint Nicholas, and the flag

def nicolas():
    coat, red, white, violet, glove = "f1ede4", "b53a38", "f7f4ec", "6d5a8a", "fbfaf6"
    hide = lambda p, c: blend(blend("cbc4b8", coat, (p.z - 0.6) / 2.2), "d9bfb2", (p.y - 3.55) * 2.5)      # noqa: E731
    # they go north until the end, which turns them east; their joints are made there at once
    east = at(turn=-90)
    north, pace = east.inverted(), 0.9
    hinge = lambda pivot, axis, *more, **hangs: joint(east @ Vector(pivot), east.to_3x3() @ Vector(axis), *more, **hangs)      # noqa: E731
    neck, sway = hinge((0, 1.75, 4.2), (0.07, 0, 0), pace), hinge((0, -0.3, 4.2), (0, 0.025, 0), pace, 0.1)
    heads = on(lambda p: neck if (north @ p).y > 1.8 and p.z > 4.25 else 0)
    puff([(0, -1.7, 3.45, 1.0), (0, -1.0, 3.35, 0.96), (0, -0.2, 3.32, 0.95), (0, 0.6, 3.35, 0.97), (0, 1.3, 3.45, 0.95), (0, 1.8, 4.1, 0.72), (0, 2.2, 4.75, 0.56), (0, 2.5, 5.3, 0.48), (0, 2.85, 5.6, 0.47),
          (0, 3.2, 5.3, 0.38), (0, 3.55, 4.95, 0.31), (0, 3.75, 4.72, 0.29)], 240, heads, hide, 0.16, even=0)
    # a leg, from the hip to the sole, half lifted: it goes back straight and comes forward bent, the hind one a quarter of a turn before the fore one
    fore, back = ((1.28, 3.0), (1.31, 1.7), (0.67, 0.2), 0.36, -0.48, 0.15), ((-1.8, 3.1), (-1.95, 1.27), (-1.48, 0.19), 0.34, 0.54, 0.32)
    for start, s, (hip, knee, sole, reach, bend, lag) in ((0, 1, fore), (0.25, 1, back), (0.5, -1, fore), (0.75, -1, back)):
        hip, knee, sole = (Vector((s * 0.5, *p)) for p in (hip, knee, sole))
        thigh = hinge(hip, (reach, 0, 0), pace, start)
        shin = hinge(knee, (bend, 0, 0), pace, start + lag, hangs=thigh)
        down = (sole - knee).normalized()
        toe = Vector((0, -down.z, down.y))
        bone = [knee.lerp(sole, d) for d in (0.68, 0.8)]
        limb = on(lambda p, knee=knee, down=down, thigh=thigh, shin=shin: shin if (north @ p - knee).dot(down) > 0.15 else thigh)
        tube([(*hip, 0.45), (*knee, 0.26), (*bone[0], 0.18), (*bone[1], 0.2)] if bend < 0 else [(*hip, 0.5), (s * 0.5, -1.5, 2.15, 0.36), (*knee, 0.22), (*bone[1], 0.2)], 6, limb, hide, ends=(0, 0), up=(1, 0, 0))
        tube([(*bone[1], 0.22), (*(sole + 0.08 * toe), 0.29)], 6, on(shin), "6a5d52", up=(1, 0, 0))
    mane = "c9c3b8"
    tube([(0, 1.1, 4.5, 0.08), (0, 1.5, 4.95, 0.34), (0, 1.95, 5.6, 0.36), (0, 2.35, 6.0, 0.28), (0, 2.85, 6.15, 0.2), (0, 3.15, 5.8, 0.02)], 5, heads, mane, ends=(0, 0), up=(1, 0, 0), flat=0.75)
    tail = hinge((0, -2.5, 3.95), (0.03, 0.16, 0), 0.6)
    tuft = hinge((0, -3.15, 2.9), (0, 0.25, 0), 0.6, -0.18, hangs=tail)
    tube([(0, -2.55, 3.95, 0.2), (0, -3.0, 3.6, 0.34), (0, -3.2, 2.6, 0.4), (0, -3.1, 1.5, 0.05)], 6, on(lambda p: tuft if p.z < 2.9 else tail), mane, ends=(0, 0), up=(1, 0, 0))
    for s in (-1, 1):
        tube([(s * 0.24, 2.7, 5.95, 0.15), (s * 0.3, 2.72, 6.5, 0)], 4, on(neck), coat, ends=(0, 0), up=(0, 1, 0))
        ball((s * 0.45, 3.12, 5.6), (0.08, 0.13, 0.14), 6, on(neck), COAL)
        tube([(s * 0.35, 3.45, 5.05, 0.06), (s * 0.75, 2.0, 4.9, 0.06), (s * 0.4, 1.0, 5.05, 0.06)], 3, on(lambda p: neck if (north @ p).y > 1.8 else sway), red, ends=(0, 0))
    for a, b in (((0, 3.42, 5.08, 0.47), (0, 3.56, 4.94, 0.45)), ((0, 2.76, 5.44, 0.68), (0, 2.92, 5.32, 0.66))):
        tube([a, b], 8, on(neck), red, ends=(0, 0), up=(1, 0, 0))
    arc = lambda y, r: [(r * math.sin(t), y, 3.35 + r * math.cos(t)) for t in (math.radians(d) for d in (-128, -95, -60, -25, 25, 60, 95, 128))]      # noqa: E731
    cloth([arc(y, 1.12) for y in (-1.35, 1.0)], violet, sides=(1,))
    for y in (1.05, -1.4):
        cloth([arc(y + d, 1.15) for d in (-0.13, 0.13)], GOLD, sides=(1,))
    # the bishop, who sways with the walk: his cope open on a white alb, its edges in gold
    first, hem = len(pieces), hinge((0, -0.5, 5.4), (0.08, 0, 0), 0.7, hangs=sway)
    turns = [math.radians(90 + d) for d in (-24, 0, 24, 40, 66, 95, 124, 152, 180, 208, 236, 265, 294, 320)]
    fold = lambda k, z: 1 + 0.05 * (k % 2) * max(0, 5.6 - z)      # noqa: E731
    # it falls to the stirrups on both sides, and behind it lies on the croup
    cope = [[(w * math.cos(t) * fold(k, z), y + d * math.sin(t) * fold(k, z), z + rise * max(0, -math.sin(t)) ** 1.5) for k, t in enumerate(turns)]
            for z, w, d, y, rise in ((2.95, 1.66, 1.5, -0.75, 1.63), (3.2, 1.63, 1.46, -0.73, 1.53), (4.3, 1.34, 1.15, -0.42, 0.76), (5.4, 1.02, 0.82, -0.12, 0), (6.3, 0.82, 0.6, -0.05, 0), (6.8, 0.4, 0.38, 0, 0))]
    skin(cope[:2], [white, white, *[GOLD] * 12])
    skin(cope[1:], [white, white, GOLD, *[red] * 10, GOLD], crease=75)
    follow(first, lambda p: hem if p.z < 5.2 else sway)
    for s, path in ((1, [(0.55, 0, 6.3, 0.36), (1.1, 0.35, 5.5, 0.4), (1.3, 1.3, 5.6, 0.4)]), (-1, [(-0.55, 0, 6.3, 0.36), (-0.98, 0.35, 5.5, 0.4), (-0.55, 1.0, 5.2, 0.4)])):
        tube(path, 6, STILL, red, ends=(0, 1))
        end = Vector(path[-1][:3])
        ball(end + Vector((-0.02 * s, 0.22, 0)), (0.27, 0.27, 0.27), 9, STILL, glove)
    ball((0, 0.1, 7.3), (0.52, 0.54, 0.58), 18, STILL, SKIN)
    puff([(0, -0.08, 7.25, 0.55), (0, -0.2, 6.85, 0.45)], 28, STILL, "eeeae2", 0.15, even=0)
    puff([(0.22, 0.42, 7.1, 0.3), (-0.22, 0.42, 7.1, 0.3), (0, 0.52, 6.75, 0.38), (0, 0.6, 6.3, 0.3), (0, 0.66, 5.95, 0.16)], 48, STILL, white, 0.14, even=0)
    ball((0, 0.68, 7.32), (0.1, 0.12, 0.1), 5, STILL, SKIN)
    # his mitre: two points, one before and one behind, that meet over the ears
    mitre, rim = at(0, 0.02, 7.62, 6, "X"), []
    for up in (0, 1, 2):
        rim.append([(0.62 * (0.88, 1, 1)[up] * math.sin(t), (0.58, 0.5, 0.17)[up] * math.cos(t), (0, 0.55, 0.62 + 0.75 * (1 - abs(math.sin(t))))[up]) for t in (k * math.tau / 12 for k in range(12))][::-1])
    loft([*rim, [(0, 0, 0.6)] * 12], STILL, red, mitre, 50)
    loft([[(x * 1.05, y * 1.05, z + d) for x, y, z in rim[0]] for d in (0, 0.24)], STILL, GOLD, mitre)
    for s in (-1, 1):
        cloth([[(w, s * (y + 0.05), z) for w in (-0.09, 0.09)] for y, z in ((0.57, 0.2), (0.5, 0.55), (0.17, 1.33))][::s], GOLD, place=mitre, sides=(-1,), thick=0.02)
        cloth([[(-0.28, s * (y + 0.04), z), (0.28, s * (y + 0.04), z)] for y, z in ((0.42, 0.72), (0.36, 0.87))][::s], GOLD, place=mitre, sides=(-1,), thick=0.02)
    # and his crosier
    x, y, z = 1.3, 1.6, 7.75
    curl = [(x, y + 0.58 + r * math.cos(t), z + r * math.sin(t), 0.12 - 0.004 * i) for i, (r, t) in enumerate((0.6 - 0.035 * i, math.pi - i * 0.72) for i in range(12))]
    tube([(x, y, 2.3, 0.1), (x, y, 7.2, 0.12), *curl], 5, STILL, GOLD, up=(1, 0, 0))
    ball((x, y, 7.05), (0.22, 0.22, 0.2), 9, STILL, "f0cc78")
    follow(first, sway)
    stamp(0, east)


def flag():
    pole, x0, x1, low, high = "e9e6dd", 0.22, 8.4, 7.4, 13.1
    lathe((0, 0, 0), [(1.15, 0), (1.05, 0.45), (0.5, 0.6)], 10, STILL, "b9b2a4", crease=40, ends=(0, 1))
    lathe((0, 0, 0), [(0.2, 0.55), (0.14, 13.4)], 8, STILL, pole)
    ball((0, 0, 13.62), (0.36, 0.36, 0.36), 18, STILL, GOLD)
    first = len(pieces)
    cols, rows = 15, 5

    def wave(i, k):
        u, v = k / cols, i / rows
        return Vector((x0 + (x1 - x0) * u * (1 - 0.03 * v), 0.14 * u ** 0.5 * math.sin(u * 9.4 - 0.9 * v), high - (high - low) * v - 0.7 * u * u + 0.14 * math.sin(u * 9.4)))
    points = [[wave(i, k) for k in range(cols + 1)] for i in range(rows + 1)]
    for band, ink_ in enumerate(("35343a", "efc53f", "c8393b")):
        cloth([row[band * 5:band * 5 + 6] for row in points], ink_, thick=0.07)
    # a wave runs along it as down the cape of the witch: by columns, further and further from the pole
    columns = [0] + [joint((x0 + (x1 - x0) * k / cols - 1.75 * (k / cols) ** 0.7, 0, 0), (0, 0, 0.5), 0.9, -1.5 * k / cols) for k in range(1, cols + 1)]
    follow(first, lambda p: columns[max(0, min(cols, round((p.x - x0) / (x1 - x0) * cols)))])


if __name__ == "__main__":
    written(sys.argv[sys.argv.index("--") + 1], globals(), LIMITS, FLYING, 120_000)
