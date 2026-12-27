"""What moves on the 3D map (frontend/src/lib/engines/living.js): birds, cars, trains, a barge, a cyclist, a balloon and a cow, with
joints that beat, pedal and sway, modelled from nothing with the tools of scenery.py. The same file comes out of every run:

    blender --background --factory-startup --python scripts/blender/movers.py -- meshinsight/web/vendor/movers-1.bin

Forward is north. What flies (FLYING) has its origin in its middle; the barge has its waterline at 0. A train is train, coach (as many
as wanted) and a train turned round: each is 24 m from coupler to coupler, and touches the next.

The file is the one scenery.py describes, plus joints:
    header     its last uint16 is the number of joints
    vertices   the 4th byte of the normal is the joint of the vertex, 0 when it is rigid
    joints     after the triangles, 52 bytes each: uint16  the model, by its place in the file; uint16  its number in the model, from 1
               float32 x 4   pivot (metres, in the rest pose), phase (turns)
               float32 x 4   axis, cycles a second
               float32 x 4   the joint it hangs on (0: none), its kind, 0, waves a metre
With turn = 2 pi * (time * cycles + phase + a share of a turn of each instance), a SWING turns about its pivot by |axis| * sin(turn)
radians, a RIPPLE moves by axis * d * sin(turn - 2 pi * d * waves), d being the distance to the pivot, a HOP by axis * |sin(turn / 2)|."""
import math
import struct
import sys
import zlib
from pathlib import Path

from mathutils import Vector, noise

sys.path.insert(0, str(Path(__file__).resolve().parent))
import scenery      # noqa: E402
from scenery import RED, STILL, WINDOW, add, around, ball, beam, blend, box, lathe, loft, packed, pieces      # noqa: E402

LAMP, PAINT = 11, 12                       # a headlight or a flame; bodywork, whose colour the paint of each instance multiplies
SWING, RIPPLE, HOP = range(3)
FLYING = "goose", "gull", "duck", "balloon"
LIMITS = {"goose": 260, "gull": 220, "duck": 340, "car": 280, "truck": 300, "train": 420, "coach": 340, "barge": 520, "cyclist": 620, "balloon": 520, "cow": 420}
LIMIT_BYTES = 110_000
WHITE, BODY, GLASS, TYRE, METAL, LIGHT = "d3d0c8", "c9c9c9", "3f4a55", "3a3b3f", "8d9298", "f3ead2"

joints, sharers = [], []                   # of the model being made: joints as the file holds them, and what shares its corners among several


# ---- joints

def joint(pivot, axis, rate, phase=0.0, kind=SWING, hangs=0, waves=0.0):
    joints.append((*pivot, phase, *axis, rate, hangs, kind, 0, waves))
    assert hangs < len(joints) <= 16
    return len(joints)


def glide(travel, rate, phase=0.0, hangs=0):
    """A joint that carries without turning, as far as the travel each way: a ripple whose pivot is a kilometre away."""
    return joint(Vector(travel).orthogonal().normalized() * 1000, Vector(travel) / 1000, rate, phase, RIPPLE, hangs)


def on(number, part=STILL):
    """The part of a piece that belongs to a joint, or whose every corner asks a function for its own."""
    if callable(number):
        sharers.append(number)
        number = 16 + len(sharers)
    return part + 32 * number


# ---- tools scenery.py does not have

def tube(path, sides, part, colour, crease=80, ends=(1, 1), flat=1.0, up=(0, 0, 1)):
    """A skin around a path of (x, y, z, radius), flattened along "up"; a radius of 0 closes it in a point."""
    points, rings, across = [Vector(p[:3]) for p in path], [], None
    for i, p in enumerate(points):
        way = (points[min(i + 1, len(points) - 1)] - points[max(i - 1, 0)]).normalized()
        across = way.cross(Vector(up)).normalized() if not i else (across - way * across.dot(way)).normalized()
        over = across.cross(way)
        rings.append([p + path[i][3] * (across * math.cos(t) + over * math.sin(t) * flat) for t in ((k + 0.5) / sides * math.tau for k in range(sides))])
    loft(rings, part, colour, crease=crease, ends=ends)


def sheet(points, faces, crease=50, solid=True):
    """One piece per part of faces (corners, part, colour): smooth across the colours."""
    points, parts = [Vector(p) for p in points], {}
    for corners, part, colour in faces:
        parts.setdefault(part, []).append((corners, colour))
    for part, held in parts.items():
        inks = [(sum((points[i] for i in (f[0], f[k], f[k + 1])), Vector()) / 3, colour) for f, colour in held for k in range(1, len(f) - 1)]
        add(points, [f for f, _ in held], part, lambda p, c, inks=inks: min(inks, key=lambda ink: (ink[0] - c).length_squared)[1], crease=crease, solid=solid)


def shell(rings, paint, crease=50):
    """A skin over rings that are open between their last point and their first; paint(i, k) gives the part and the colour of the panel
    k between the rings i and i + 1, or None to leave it out; the rings -1 and -2 are the ends."""
    n, faces = len(rings[0]), []
    for i in range(len(rings) - 1):
        faces += [((i * n + k, i * n + k + 1, (i + 1) * n + k + 1, (i + 1) * n + k), paint(i, k)) for k in range(n - 1)]
    faces += [(tuple(range(n))[::-1], paint(-1, 0)), (tuple(range((len(rings) - 1) * n, len(rings) * n)), paint(-2, 0))]
    sheet([p for ring in rings for p in ring], [(f, *ink) for f, ink in faces if ink], crease)


def panel(corners, part, colour, lift=0.0, out=(0, 0, 1)):
    """A flat thing, seen from the side "out" is on, a little above what it is laid on."""
    corners = [Vector(p) for p in corners]
    way = (corners[1] - corners[0]).cross(corners[2] - corners[0]).normalized()
    if way.dot(Vector(out)) < 0:
        corners, way = corners[::-1], -way
    add([p + way * lift for p in corners], [tuple(range(len(corners)))], part, colour, shades=False)


def wheel(x, y, r, wide, rim=METAL):
    """A wheel on the ground, seen from its side of the road; its tread is made where it leaves the body only."""
    s, sides = math.copysign(1, x), 10
    disc = [(x, y + r * math.cos((k + 0.5) / sides * math.tau), r + r * math.sin((k + 0.5) / sides * math.tau)) for k in range(sides)]      # it stands on a corner
    panel(disc, STILL, TYRE, out=(s, 0, 0))
    panel([(x, y + 0.6 * r * math.cos(k / 6 * math.tau), r + 0.6 * r * math.sin(k / 6 * math.tau)) for k in range(6)], STILL, rim, 0.05 * r, (s, 0, 0))
    low = [disc[k % sides] for k in range(sides // 2, sides + 1)]
    add([*low, *((px - s * wide, py, pz) for px, py, pz in low)], [(k, k + 1, k + 1 + len(low), k + len(low))[::int(s)] for k in range(len(low) - 1)], STILL, "2d2e31", crease=75)


def wing(s, stations, inner, outer, elbow, top, under):
    """One wing (s is 1 to the east) over stations (x, y of the leading edge, chord, z, thickness): the colour of its top is asked for
    how far out (the station) and how far back (0, 1, 2) a panel is. Past the elbow it hangs on the outer joint."""
    points = [(s * x, lead - chord * back, z + thick * rise) for x, lead, chord, z, thick in stations for back, rise in ((0, 0), (0.28, 1), (0.7, 0.7), (1, 0))]
    part, faces = on(lambda p: outer if abs(p.x) > elbow else inner), []
    for i in range(len(stations) - 1):
        a, b = 4 * i, 4 * i + 4
        faces += [((a + k, a + k + 1, b + k + 1, b + k), part, top(i, k)) for k in range(3)] + [((a + 3, a, b, b + 3), part, under(i))]
    faces = [(f if s > 0 else f[::-1], *ink) for f, *ink in faces]
    sheet(points, faces, 60, solid=False)


# ---- birds: the body falls while the wings rise, the head stays where it was, the tip of a wing follows its shoulder

def flap(rate, inner, outer, lag, shoulder, elbow, fall, neck, still):
    """Their joints: body, head, then inner and outer wing on either side."""
    body = glide((0, 0, -fall), rate)
    head = joint(neck, (still, 0, 0), rate, hangs=body)
    arms = []
    for s in (1, -1):
        arm = joint((s * shoulder[0], 0, shoulder[1]), (0, -s * inner, 0), rate, hangs=body)
        arms.append((arm, joint((s * elbow[0], 0, elbow[1]), (0, -s * outer, 0), rate, -lag, hangs=arm)))
    return body, head, arms


def goose():
    black, brown, buff, white, quill = "2e2b2b", "7d6a57", "b7a78f", WHITE, "453c36"
    body, head, arms = flap(1.2, 0.44, 0.42, 0.15, (0.09, 0.05), (0.42, 0.1), 0.05, (0, 0.14, 0), 0.1)
    rings = [(-0.70, 0.035, 0.07, 0.008), (-0.66, 0.032, 0.115, 0.014), (-0.54, 0.02, 0.1, 0.05), (-0.38, 0, 0.165, 0.125), (-0.12, -0.01, 0.185, 0.155), (0.06, 0, 0.14, 0.125), (0.18, 0.03, 0.075, 0.075),
             (0.38, 0.05, 0.05, 0.052), (0.49, 0.07, 0.066, 0.07), (0.575, 0.062, 0.05, 0.052), (0.70, 0.035, 0.018, 0.012)]

    def plumage(p, c):
        if c.y > 0.18:
            return white if 0.38 < c.y < 0.49 and c.z < 0.085 else black
        if c.y < -0.54:
            return black
        return white if c.y < -0.38 else brown if c.z > 0.05 else buff
    loft([around(y, 0, z, w, h, 8) for y, z, w, h in rings], on(lambda p: head if p.y > 0.17 else body), plumage, ends=(1, 1))
    for s, (inner, outer) in zip((1, -1), arms):
        wing(s, [(0.05, 0.06, 0.42, 0.05, 0.045), (0.25, 0.10, 0.38, 0.075, 0.045), (0.42, 0.11, 0.33, 0.1, 0.035), (0.62, 0.02, 0.26, 0.1, 0.022), (0.76, -0.09, 0.14, 0.095, 0.012), (0.8, -0.17, 0.04, 0.09, 0)],
             inner, outer, 0.43, lambda i, k: quill if k == 2 or i > 2 else ("8d7963", "7a6754")[k], lambda i: "9c8d7b" if i < 3 else "5d524a")


def gull():
    white, grey, black, bill = WHITE, "87929c", "35373b", "d9a441"
    body, head, arms = flap(0.8, 0.2, 0.2, 0.14, (0.05, 0.03), (0.3, 0.09), 0.018, (0, 0.12, 0), 0.05)
    rings = [(-0.31, 0.01, 0.09, 0.008), (-0.19, 0.008, 0.05, 0.03), (-0.03, 0, 0.082, 0.072), (0.1, 0, 0.07, 0.066), (0.17, 0.012, 0.05, 0.052), (0.225, 0.015, 0.047, 0.05), (0.265, 0.01, 0.022, 0.024), (0.32, -0.004, 0.006, 0.009)]
    loft([around(y, 0, z, w, h, 8) for y, z, w, h in rings], on(lambda p: head if p.y > 0.15 else body), lambda p, c: bill if c.y > 0.265 else grey if c.z > 0.03 and -0.17 < c.y < 0.1 else white, ends=(1, 1))
    for s, (inner, outer) in zip((1, -1), arms):
        wing(s, [(0.03, 0.09, 0.2, 0.03, 0.022), (0.16, 0.13, 0.19, 0.065, 0.022), (0.3, 0.15, 0.165, 0.09, 0.018), (0.46, 0.08, 0.13, 0.085, 0.012), (0.58, 0, 0.09, 0.075, 0.008), (0.7, -0.11, 0.02, 0.06, 0)],
             inner, outer, 0.31, lambda i, k: black if i > 2 else white if k == 2 else grey, lambda i: white if i < 3 else "6d7176")


def duck():
    """A mallard drake."""
    green, white, breast, grey, back, black, bill, blue = "1f7a52", "dcd9d1", "77482f", "b9b4aa", "8a7c6d", "2d2c30", "e0b429", "2a56ad"
    body, head, arms = flap(1.8, 0.5, 0.42, 0.14, (0.07, 0.035), (0.23, 0.065), 0.03, (0, 0.08, 0.01), 0.09)
    rings = [(-0.33, 0.035, 0.05, 0.006), (-0.25, 0.025, 0.07, 0.035), (-0.15, 0.005, 0.1, 0.085), (0.03, 0, 0.112, 0.1), (0.115, 0.01, 0.084, 0.08), (0.155, 0.02, 0.058, 0.058), (0.172, 0.024, 0.054, 0.054)]

    def plumage(p, c):
        if c.y > 0.155 or c.y < -0.25:
            return white
        return breast if c.y > 0.03 else black if c.y < -0.15 else back if c.z > 0.05 else grey
    loft([around(y, 0, z, w, h, 10) for y, z, w, h in rings], on(lambda p: head if p.y > 0.15 else body), plumage, ends=(1, 0))
    loft([around(y, 0, z, w, h, 10) for y, z, w, h in ((0.17, 0.024, 0.052, 0.052), (0.21, 0.034, 0.062, 0.066), (0.262, 0.034, 0.057, 0.059), (0.303, 0.022, 0.024, 0.022))], on(head), lambda p, c: blend(green, "2f9a68", (p.z - 0.03) * 14))
    loft([around(y, 0, z, w, h, 6) for y, z, w, h in ((0.29, 0.02, 0.027, 0.02), (0.345, 0.01, 0.027, 0.009), (0.365, 0.008, 0.016, 0.005))], on(head), bill, ends=(0, 1))
    for s, (inner, outer) in zip((1, -1), arms):
        panel([(s * 0.047, 0.265, 0.062), (s * 0.055, 0.25, 0.05), (s * 0.05, 0.248, 0.07)], on(head), "17181a", 0.005, (s, 0.4, 0.5))
        wing(s, [(0.04, 0.09, 0.2, 0.04, 0.025), (0.13, 0.11, 0.2, 0.055, 0.025), (0.23, 0.115, 0.18, 0.065, 0.02), (0.33, 0.06, 0.14, 0.065, 0.013), (0.42, -0.02, 0.08, 0.06, 0.007), (0.46, -0.08, 0.02, 0.055, 0)],
             inner, outer, 0.24, lambda i, k: (blue if i == 1 else "8f8377") if k == 2 and i < 2 else ("9c9184", "85796d", "5b524b")[k] if i < 3 else "5b524b", lambda i: white if i < 2 else "a39c92")
        # the white edge of the blue patch
        points = [(s * x, y, z) for x, y, z in ((0.13, -0.088, 0.056), (0.23, -0.063, 0.066), (0.23, -0.083, 0.063), (0.13, -0.108, 0.053))]
        panel(points, on(inner), white, 0.003)
        tube([(s * 0.03, -0.2, -0.03, 0.008), (s * 0.032, -0.295, -0.008, 0.017)], 3, on(body), "d9772e", ends=(0, 1))
    tube([(0, -0.24, 0.055, 0.014), (0, -0.29, 0.085, 0.012), (0, -0.27, 0.115, 0)], 3, on(body), black, ends=(0, 0), up=(1, 0, 0))


# ---- what rolls

def car():
    # from the nose to the tail: y, then half width and height of the sill, the waist, the belt and the roof
    rings = [[(s * x, y, z) for s, x, z in ((-1, *a), (-1, *b), (-1, *c), (-1, *d), (1, *d), (1, *c), (1, *b), (1, *a))] for y, a, b, c, d in (
        (2.0, (0.52, 0.34), (0.58, 0.48), (0.54, 0.62), (0.42, 0.67)), (1.84, (0.74, 0.27), (0.79, 0.5), (0.73, 0.72), (0.55, 0.79)), (1.3, (0.84, 0.25), (0.89, 0.58), (0.82, 0.84), (0.62, 0.93)),
        (0.88, (0.85, 0.25), (0.88, 0.6), (0.82, 0.92), (0.66, 1.0)), (0.08, (0.85, 0.25), (0.88, 0.62), (0.83, 0.96), (0.6, 1.43)), (-0.65, (0.85, 0.25), (0.88, 0.62), (0.83, 0.98), (0.61, 1.5)),
        (-1.42, (0.85, 0.25), (0.9, 0.62), (0.83, 1.0), (0.58, 1.42)), (-1.8, (0.8, 0.27), (0.85, 0.6), (0.79, 0.95), (0.62, 1.02)), (-2.0, (0.66, 0.36), (0.72, 0.5), (0.68, 0.72), (0.52, 0.8)))]

    def paint(i, k):
        if i in (0, 7) and k in (1, 5):
            return (RED, "b8483d") if i else (LAMP, LIGHT)
        glazed = i in (3, 6) and k == 3 or i in (3, 4, 5) and k in (2, 4)
        return (STILL, GLASS) if glazed else (PAINT, BODY)
    shell(rings, paint, 42)
    for s in (-1, 1):
        for y in (1.27, -1.24):
            wheel(s * 0.93, y, 0.34, 0.2)
        panel([(s * 0.835, -0.3, 0.95), (s * 0.835, -0.42, 0.95), (s * 0.61, -0.42, 1.475), (s * 0.61, -0.3, 1.465)], PAINT, BODY, 0.015, (s, 0, 0))
        box((s * 0.87, 0.72, 0.9), (0.3, 0.14, 0.17), PAINT, BODY, sides="NST" + ("E" if s > 0 else "W"))
    panel([(-0.34, 2.0, 0.37), (0.34, 2.0, 0.37), (0.34, 2.0, 0.5), (-0.34, 2.0, 0.5)], STILL, TYRE, 0.02, (0, 1, 0))
    panel([(-0.26, -2.0, 0.52), (0.26, -2.0, 0.52), (0.26, -2.0, 0.65), (-0.26, -2.0, 0.65)], STILL, WHITE, 0.02, (0, -1, 0))


def truck():
    pale, trim, dark = "c3c6c8", "9aa0a5", "4a4d52"
    # the cab, by its height: half width, front, chamfer
    plan = lambda z, w, front, cut: [(-w, 2.55, z), (-w, front - cut, z), (-w + cut, front, z), (w - cut, front, z), (w, front - cut, z), (w, 2.55, z)]      # noqa: E731
    rings = [plan(0.42, 1.08, 4.36, 0.2), plan(0.62, 1.2, 4.5, 0.28), plan(1.55, 1.2, 4.5, 0.3), plan(2.5, 1.14, 4.3, 0.32), plan(2.78, 1.0, 4.05, 0.3)]
    shell(rings, lambda i, k: (STILL, GLASS) if i == 2 and k in (1, 2, 3) else (STILL, trim) if i == 0 else None if i == -1 else (PAINT, BODY), 45)
    # the deflector, up to the top of the box
    panel([(-0.95, 3.75, 2.8), (0.95, 3.75, 2.8), (1.1, 2.62, 3.42), (-1.1, 2.62, 3.42)], PAINT, BODY, out=(0, 0.3, 1))
    for s in (-1, 1):
        panel([(s * 0.95, 3.75, 2.8), (s * 1.1, 2.62, 3.42), (s * 1.02, 2.62, 2.76)], PAINT, BODY, out=(s, 0, 0))
        panel([(s * 1.2, 3.95, 1.6), (s * 1.2, 2.95, 1.6), (s * 1.147, 2.95, 2.42), (s * 1.147, 3.8, 2.42)], STILL, GLASS, 0.03, (s, 0, 0))
        box((s * 1.36, 4.1, 1.75), (0.2, 0.16, 0.62), STILL, dark, sides="NST" + ("E" if s > 0 else "W"))
        panel([(s * 0.62, 4.5, 0.74), (s * 0.95, 4.5, 0.74), (s * 0.95, 4.5, 0.98), (s * 0.62, 4.5, 0.98)], LAMP, LIGHT, 0.03, (0, 1, 0))
        panel([(s * 0.75, -4.4, 0.66), (s * 1.15, -4.4, 0.66), (s * 1.15, -4.4, 0.9), (s * 0.75, -4.4, 0.9)], RED, "b8483d", 0.06, (0, -1, 0))
        wheel(s * 1.23, 3.5, 0.48, 0.3)
        for y in (-1.9, -3.05):
            wheel(s * 1.23, y, 0.48, 0.3, rim=trim)
        # the band on its side, and the guard between the wheels
        panel([(s * 1.28, 2.35, 1.5), (s * 1.28, -4.35, 1.5), (s * 1.28, -4.35, 2.0), (s * 1.28, 2.35, 2.0)], PAINT, BODY, 0.03, (s, 0, 0))
        panel([(s * 1.18, 2.4, 0.5), (s * 1.18, -1.25, 0.5), (s * 1.18, -1.25, 0.95), (s * 1.18, 2.4, 0.95)], STILL, trim, out=(s, 0, 0))
    box((0, -0.95, 0.6), (2.0, 6.9, 0.45), STILL, dark, sides="S")
    hold = [[(s * x, y, z) for s, x, z in ((-1, 1.28, 0.98), (-1, 1.28, 3.38), (-1, 1.14, 3.55), (1, 1.14, 3.55), (1, 1.28, 3.38), (1, 1.28, 0.98))] for y in (2.4, 2.32, -4.32, -4.42)]
    for y, ring in ((2.4, hold[0]), (-4.42, hold[3])):
        ring[:] = [(x * 0.95, y, 0.98 + (z - 0.98) * 0.975) for x, _, z in ring]
    shell(hold, lambda i, k: (STILL, "d0d2d2" if k == 2 else pale), 40)
    panel([(-0.02, -4.42, 1.05), (0.02, -4.42, 1.05), (0.02, -4.42, 3.4), (-0.02, -4.42, 3.4)], STILL, dark, 0.03, (0, -1, 0))


SECTION = (1.2, 0.5), (1.4, 0.72), (1.42, 1.15), (1.42, 2.25), (1.4, 3.15), (1.27, 3.5), (0.92, 3.78), (0.36, 3.9)      # half a railway car: half width, height


def carriage(nose, doors, panes):
    """A railway car from its back (-11.7 m) to its front, cut into bands by SECTION."""
    grey, dark, blue, red, roof, yellow = "bfc4c7", "343d47", "2c5a9c", "b5403c", "8f969b", "dfb431"
    rings = []
    for y, wide, tall, sink in ((-11.7, 1, 1, 0), *nose):
        low = [(x * wide, y, 0.5 + sink + (z - 0.5) * tall) for x, z in SECTION]
        rings.append([(-x, y, z) for x, y, z in low] + low[::-1])
    n, last = len(rings[0]), len(rings) - 2

    def paint(i, k):
        k = min(k, n - 2 - k)
        if i < 0:
            return (STILL, dark if i == -1 or len(rings) == 2 else grey)
        if len(rings) > 2 and i >= last - 1 and k > 4:       # the windscreen, and the roof that comes down to it
            return (STILL, dark)
        return (STILL, ("5d646a", blue if i else grey, grey, dark, blue if i < max(1, last - 1) else dark, roof, roof, "a0a6aa")[k])
    shell(rings, paint, 48)
    for s in (-1, 1):
        for y in doors:
            panel([(s * 1.42, y - 0.75, 0.74), (s * 1.42, y + 0.75, 0.74), (s * 1.42, y + 0.75, 3.2), (s * 1.42, y - 0.75, 3.2)], STILL, yellow, 0.05, (s, 0, 0))
            for d in (-0.36, 0.36):
                panel([(s * 1.42, y + d - 0.24, 2.25), (s * 1.42, y + d + 0.24, 2.25), (s * 1.42, y + d + 0.24, 3.0), (s * 1.42, y + d - 0.24, 3.0)], WINDOW, "4b5966", 0.09, (s, 0, 0))
        for a, b in panes:
            panel([(s * 1.42, a, 2.32), (s * 1.42, b, 2.32), (s * 1.42, b, 3.05), (s * 1.42, a, 3.05)], WINDOW, "5a6b7a", 0.05, (s, 0, 0))
        panel([(s * 1.42, -11.6, 1.95), (s * 1.42, 9.2, 1.95), (s * 1.42, 9.2, 2.15), (s * 1.42, -11.6, 2.15)] if len(rings) > 2 else [(s * 1.42, -11.6, 1.95), (s * 1.42, 11.6, 1.95), (s * 1.42, 11.6, 2.15), (s * 1.42, -11.6, 2.15)], STILL, red, 0.03, (s, 0, 0))
    for y in (-8.3, 8.0):
        box((0, y, 0.2), (2.3, 3.6, 0.5), STILL, "43474c", sides="NSEW")
        for s in (-1, 1):
            for d in (-1.2, 1.2):
                panel([(s * 1.2, y + d + 0.45 * math.cos(k / 8 * math.tau), 0.45 + 0.45 * math.sin(k / 8 * math.tau)) for k in range(8)], STILL, "2f3236", out=(s, 0, 0))
    bellows(-1)


def bellows(way):
    """What ties a car to the next, up to the plane where they meet."""
    box((0, way * 11.84, 0.95), (2.1, 0.32, 2.6), STILL, "3b3f45", sides="EWT" + ("N" if way > 0 else "S"))


def unit(y, long, tall=0.26):
    """A box of air conditioning on a roof."""
    box((0, y, 3.84), (1.5, long, tall), STILL, "b4babd", top=0.86)


def train():
    carriage([(9.3, 1, 1, 0), (10.3, 0.985, 0.985, 0), (11.2, 0.93, 0.83, 0), (11.75, 0.82, 0.52, 0.02), (11.95, 0.66, 0.4, 0.08)], (-5.6, 5.4), [(-10.9, -8.9), (-8.6, -6.8), (-4.4, -2.2), (-1.9, 0.3), (0.6, 4.2), (6.6, 8.6)])
    for s in (-1, 1):
        panel([(s * 0.42, 11.95, 1.4), (s * 0.86, 11.95, 1.36), (s * 0.84, 11.95, 1.62), (s * 0.5, 11.95, 1.66)], LAMP, LIGHT, 0.04, (0, 1, 0))
        panel([(s * 0.52, 11.95, 1.02), (s * 0.86, 11.95, 1.02), (s * 0.86, 11.95, 1.22), (s * 0.52, 11.95, 1.22)], RED, "b8483d", 0.04, (0, 1, 0))
    box((0, 11.8, 0.62), (0.4, 0.4, 0.34), STILL, "3b3f45", sides="NEWT")
    unit(3.2, 3.4)
    unit(-1.8, 3.4)
    # the pantograph
    for a, b in (((-0.45, -8.2, 3.9), (0, -7.0, 4.45)), ((0.45, -8.2, 3.9), (0, -7.0, 4.45)), ((0, -7.0, 4.45), (0, -8.4, 5.0)), ((-0.85, -8.4, 5.02), (0.85, -8.4, 5.02))):
        beam(a, b, 0.09, STILL, "55595f")


def coach():
    carriage([(11.7, 1, 1, 0)], (-6, 6), [(-10.9, -9.1), (-8.8, -7.2), (-4.8, -2.6), (-2.3, -0.1), (0.1, 2.3), (2.6, 4.8), (7.2, 8.8), (9.1, 10.9)])
    bellows(1)
    for y in (-7, 0, 7):
        unit(y, 3)


# ---- what floats

def barge():
    navy, green, rust, cream, deck, slate, sea = "34424e", "4c7a68", "9c4a3a", WHITE, "8b8f8c", "767f86", 0.12
    hull = joint((0, 0, 0), (0, 0.012, 0), sea)
    flag = joint((0, -18.6, 3.75), (0.16, 0, 0.02), 1.1, kind=RIPPLE, hangs=hull, waves=0.42)
    base, all_ = on(lambda p: hull if p.z > 0.05 else 0), on(hull)
    # from the stern round by the east: half width at the water, half width of the deck, y
    plan = (1.0, 1.35, -18.7), (1.8, 2.15, -18.1), (2.35, 2.5, -16.5), (2.45, 2.5, 13.6), (2.0, 2.3, 16.1), (1.1, 1.65, 17.9), (0, 0, 19)
    side = [(w, d, y) for w, d, y in plan] + [(-w, -d, y) for w, d, y in plan[-2::-1]]
    rise = lambda y: 1.15 + 0.85 * max(0, (y - 12.5) / 6.5) ** 1.6 + 0.25 * max(0, (-y - 14) / 5) ** 2      # noqa: E731
    out = lambda w, d, y, f, z: (w + (d - w) * f, y - (0.9 if y == 19 else 0.3 if y > 15 else 0) * (1 - f), z)      # noqa: E731
    rings = [[out(w, d, y, f, z(y)) for w, d, y in side] for f, z in ((0, lambda y: 0), (0.75, lambda y: rise(y) - 0.42), (0.85, lambda y: rise(y) - 0.2), (1, lambda y: rise(y) + 0.12))]
    n = len(side)
    sheet([p for ring in rings for p in ring], [((i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k), base, (navy, cream, green)[i]) for i in range(3) for k in range(n)], 50)
    floor = [(x * 0.96, y - (0.25 if y > 0 else -0.1), rise(y) + 0.07) for x, y, _ in rings[3]]
    # the deck in strips from side to side, lower than its edge
    add(floor, [(6, 7, 5), (5, 7, 8, 4), (4, 8, 9, 3), (3, 9, 10, 2), (2, 10, 11, 1), (1, 11, 12, 0)], all_, lambda p, c: green if c.y > 14 else deck, shades=False)
    # the hold: its coaming, and covers one over the other
    box((0, 2.2, 1.0), (4.0, 23.4, 0.85), all_, slate)
    for k in range(9):
        a, up = -9.35 + 2.6 * k, 0.12 * (k % 2)
        w, y0, y1 = 1.95 + up / 3, a - up / 2, a + 2.6 + up / 2
        arch = [(-w, 1.75), (-w, 1.98 + up), (-w * 0.5, 2.28 + up), (w * 0.5, 2.28 + up), (w, 1.98 + up), (w, 1.75)]
        rows = [(x, y, z) for y in (y0, y1) for x, z in arch]
        add(rows, [(i, i + 1, i + 7, i + 6) for i in range(5)] + ([(0, 5, 4, 3, 2, 1), (6, 7, 8, 9, 10, 11)] if k % 2 or k in (0, 8) else []), all_, "a9b2b1" if k % 2 else "b7bdba", crease=35, solid=True, shades=False)
    # the wheelhouse
    y, w, d = -11.6, 1.45, 1.15
    box((0, y, 1.1), (2 * w, 2 * d, 1.55), all_, cream, sides="NSEW")
    box((0, y, 2.62), (2 * w - 0.1, 2 * d - 0.1, 1.05), all_, cream, sides="NSEW", top=0.94)
    box((0, y, 3.64), (2 * w + 0.45, 2 * d + 0.6, 0.2), all_, "a8483a", top=0.9)
    for s in (-1, 1):
        panel([(s * (w - 0.05), y - d + 0.25, 2.72), (s * (w - 0.05), y + d - 0.25, 2.72), (s * (w - 0.12), y + d - 0.3, 3.55), (s * (w - 0.12), y - d + 0.3, 3.55)], on(hull, WINDOW), "5a6b7a", 0.04, (s, 0, 0))
        for way in (-1, 1):
            panel([(s * 0.08, y + way * (d - 0.05), 2.72), (s * (w - 0.2), y + way * (d - 0.05), 2.72), (s * (w - 0.25), y + way * (d - 0.11), 3.55), (s * 0.08, y + way * (d - 0.11), 3.55)], on(hull, WINDOW), "5a6b7a", 0.04, (0, way, 0))
        for yy in (-14.2, -15.5, -16.8):
            panel([(s * 1.9, yy - 0.35, 1.45), (s * 1.9, yy + 0.35, 1.45), (s * 1.9, yy + 0.35, 1.85), (s * 1.9, yy - 0.35, 1.85)], on(hull, WINDOW), "5a6b7a", 0.03, (s, 0, 0))
        lathe((s * 1.2, 15.6, 1.4), [(0.16, 0), (0.16, 0.55), (0, 0.6)], 5, all_, TYRE)
    # the cabin, and the skipper's car on its roof
    box((0, -15.3, 1.05), (3.8, 5.0, 1.1), all_, cream, sides="NSEW")
    box((0, -15.3, 2.12), (4.1, 5.3, 0.14), all_, "a8483a")
    skipper(hull, -15.2, 2.26)
    # at the bow, a winch and a mast with its light
    box((0, 15.2, 1.45), (1.5, 0.8, 0.6), all_, rust, top=0.8)
    beam((0, 16.6, 1.6), (0, 16.6, 4.1), 0.07, all_, cream)
    lathe((0, 16.6, 4.1), [(0.16, 0), (0.16, 0.25), (0, 0.35)], 4, on(hull, LAMP), LIGHT)
    beam((0, -18.5, 1.4), (0, -18.5, 4.5), 0.06, all_, cream)
    rows = [[(0.14 * math.sin(2.2 * k / 6 * math.pi) * k / 6, -18.55 - 2.6 * k / 6, z - 0.05 * k / 6) for z in (3.05, 4.45)] for k in range(7)]
    waving = on(lambda p: flag if p.y < -18.6 else hull)
    for turned in (1, -1):
        add([p for row in rows for p in row], [(2 * k, 2 * k + 1, 2 * k + 3, 2 * k + 2)[::turned] for k in range(6)], waving, lambda p, c: ("2c2b30", "e9bd3c", "c23a37")[min(2, int((-18.55 - c.y) / 2.6 * 3))], shades=False)


def skipper(hull, far, high):
    """A car seen from afar, on a deck."""
    rings = [[(-x, far + y, high + z) for x, z in (a, b, c)] + [(x, far + y, high + z) for x, z in (c, b, a)] for y, a, b, c in (
        (1.8, (0.66, 0.25), (0.7, 0.5), (0.55, 0.62)), (0.85, (0.8, 0.25), (0.82, 0.8), (0.65, 0.88)), (0.15, (0.8, 0.25), (0.82, 0.86), (0.6, 1.36)), (-1.2, (0.8, 0.25), (0.82, 0.88), (0.58, 1.36)), (-1.8, (0.7, 0.28), (0.76, 0.6), (0.6, 0.85)))]
    shell(rings, lambda i, k: (on(hull), GLASS) if i in (1, 3) and k == 2 or i in (1, 2) and k in (1, 3) else (on(hull, PAINT), BODY), 42)
    for s in (-1, 1):
        for y in (1.1, -1.1):
            panel([(s * 0.84, far + y + 0.3 * math.cos(k / 7 * math.tau), high + 0.3 + 0.3 * math.sin(k / 7 * math.tau)) for k in range(7)], on(hull), TYRE, 0.02, (s, 0, 0))


# ---- a cyclist

def cyclist():
    pace, crank, axle = 0.95, 0.17, Vector((0, -0.03, 0.30))
    frame, skin, trousers, shoe, hair = "3d8f86", "d8a585", "3f4d68", "e4e1da", "5a3d2c"
    sway = joint((0, -0.2, 0.95), (0, 0.035, 0), pace)
    hip, thigh, shin = Vector((0, -0.2, 0.99)), 0.42, 0.43

    def circle(r, rate, phase):
        """Round and round, without turning: forward at the top."""
        return glide((0, r, 0), rate, phase - 0.25, glide((0, 0, r), rate, phase))

    def knee(turn):
        """Where the knee is, with the pedal there."""
        ankle = axle + Vector((0, -crank * math.cos(turn) - 0.07, crank * math.sin(turn) + 0.11))
        way = ankle - hip
        far = min(way.length, thigh + shin - 0.002)
        bend = math.acos((thigh ** 2 + far ** 2 - shin ** 2) / (2 * thigh * far))
        return math.atan2(way.z, way.y) + bend
    # the thigh follows the pedal as nearly as one sine can: its middle, its reach and its phase over a turn
    turns = [k / 64 * math.tau for k in range(64)]
    lean = sum(knee(t) for t in turns) / 64
    a, b = sum(knee(t) * math.sin(t) for t in turns) / 32, sum(knee(t) * math.cos(t) for t in turns) / 32
    for s, phase in ((1, 0.0), (-1, 0.5)):
        pedal = circle(crank, pace, phase)
        leg = joint(hip, (math.hypot(a, b), 0, 0), pace, phase + math.atan2(b, a) / math.tau)
        bent = hip + Vector((0, math.cos(lean), math.sin(lean))) * thigh
        ankle = axle + Vector((0, -0.07, 0.11))
        x = s * 0.105
        limb = on(lambda p, leg=leg, pedal=pedal: pedal if p.z < 0.5 else leg)
        tube([(x * 0.8, hip.y, hip.z, 0.085), (x, bent.y, bent.z, 0.062)], 6, limb, trousers, ends=(0, 0), up=(1, 0, 0))
        tube([(x, bent.y - 0.005, bent.z + 0.02, 0.064), (x, ankle.y, ankle.z, 0.04)], 6, limb, trousers, ends=(1, 0), up=(1, 0, 0))
        loft([[(x + dx * w, axle.y + y, axle.z + z) for dx, z in ((-1, 0.015), (1, 0.015), (0.8, h), (-0.8, h))] for y, w, h in ((-0.13, 0.036, 0.11), (-0.03, 0.04, 0.12), (0.12, 0.034, 0.05))], on(pedal), shoe, crease=50, ends=(1, 1))
        box((x, axle.y + 0.01, axle.z - 0.015), (0.09, 0.09, 0.03), on(pedal), TYRE, sides="NSEW")
        arm = [[(s * d, axle.y + 0.022 * math.cos(t), axle.z + 0.022 * math.sin(t)) for t in (k / 4 * math.tau for k in range(4))] for d in (0.045, 0.062)]
        loft(arm, on(lambda p, pedal=pedal: pedal if abs(p.x) > 0.055 else 0), METAL, ends=(1, 1))
    # wheels whose spokes turn: one end is held by the hub, the other goes round
    spin, r, sides = 2.1, 0.34, 12
    spokes = [circle(0.29, spin, k / 3) for k in range(3)]
    for y in (-0.52, 0.55):
        rim = [[(x, y + q * math.cos(k / sides * math.tau), r + q * math.sin(k / sides * math.tau)) for x, q in ((-0.022, r - 0.035), (0, r), (0.022, r - 0.035))] for k in range(sides)]
        add([p for ring in rim for p in ring], [(3 * k + i, 3 * k + (i + 1) % 3, 3 * ((k + 1) % sides) + (i + 1) % 3, 3 * ((k + 1) % sides) + i) for k in range(sides) for i in range(3)], STILL, TYRE, crease=60)
        for spoke in spokes:
            loft([[(d, y + 0.012 * math.cos(t), r + 0.012 * math.sin(t)) for t in (k / 3 * math.tau for k in range(3))] for d in (-0.012, 0.012)], on(lambda p, spoke=spoke: spoke if p.x > 0 else 0), "c9ccce")
        beam((-0.05, y, r), (0.05, y, r), 0.035, STILL, METAL, 3, ends=(1, 1))
    post, head, rear, front = (0, -0.21, 0.86), (0, 0.36, 0.86), (0, -0.52, 0.34), (0, 0.55, 0.34)
    for p, q, thick in ((axle, post, 0.024), (axle, head, 0.027), (post, head, 0.022), (post, rear, 0.017), (axle, rear, 0.018), ((0, 0.32, 1.02), front, 0.022)):
        beam(p, q, thick, STILL, frame)
    beam((-0.25, 0.27, 1.06), (0.25, 0.27, 1.06), 0.018, STILL, METAL, 3, ends=(1, 1))
    loft([[(x * w, y, 0.9 + z) for x, z in ((-1, 0), (1, 0), (0.6, 0.05), (-0.6, 0.05))] for y, w in ((-0.36, 0.09), (-0.22, 0.075), (-0.05, 0.025))], STILL, "3a3436", ends=(1, 1))
    # a basket on the back, its lamp before and its light behind
    corners = (1, -0.6), (1, 0.6), (0.6, 1), (-0.6, 1), (-1, 0.6), (-1, -0.6), (-0.6, -1), (0.6, -1)
    loft([[(x * r, -0.55 + y * r, z) for x, y in corners] for r, z in ((0.14, 0.72), (0.17, 0.92))], STILL, "a5793f", crease=50, ends=(0, 1))
    box((0, 0.46, 0.8), (0.09, 0.08, 0.09), LAMP, LIGHT, sides="NEWT")
    box((0, -0.72, 0.62), (0.09, 0.05, 0.08), RED, "b8483d", sides="SEWT")
    # the rider
    loft([[(w * math.cos(t), y + d * math.sin(t), z) for t in ((k + 0.5) / 8 * math.tau for k in range(8))] for z, y, w, d in ((0.93, -0.21, 0.15, 0.13), (1.18, -0.17, 0.155, 0.13), (1.4, -0.1, 0.18, 0.11), (1.47, -0.08, 0.1, 0.08))], on(sway, PAINT), BODY, ends=(1, 1))
    for s in (-1, 1):
        held = on(lambda p: sway if p.z > 1.09 else 0)
        tube([(s * 0.17, -0.1, 1.4, 0.052), (s * 0.23, 0.02, 1.2, 0.042)], 5, PAINT + held, BODY, ends=(1, 0), up=(1, 0, 0))
        tube([(s * 0.23, 0.02, 1.2, 0.04), (s * 0.22, 0.25, 1.08, 0.034)], 5, held, skin, ends=(0, 1), up=(1, 0, 0))
    beam((0, -0.075, 1.45), (0, -0.05, 1.55), 0.045, on(sway), skin, 5)
    ball((0, -0.03, 1.62), (0.085, 0.1, 0.11), 14, on(sway), skin)
    loft([[(w * math.cos(t), y + d * math.sin(t), z + 0.03 * math.sin(t)) for t in ((k + 0.5) / 8 * math.tau for k in range(8))] for z, y, w, d in ((1.625, -0.055, 0.1, 0.12), (1.7, -0.055, 0.092, 0.112), (1.745, -0.055, 0.04, 0.05))], on(sway), hair, ends=(0, 1))


# ---- a balloon

def balloon():
    cream, sun, wicker, n = "d8d0bd", "d8a23a", "a27443", 20
    basket = joint((0, 0, -4.6), (0.08, 0.05, 0), 0.16)
    flame = joint((0, 0, -6.2), (0, 0, 0.55), 0.9, kind=HOP, hangs=basket)
    profile = [(1.35, -4.7), (2.75, -3.1), (4.5, -1.1), (6.0, 1.1), (6.85, 3.4), (6.75, 5.4), (5.4, 7.4), (3.0, 8.65), (1.1, 8.98), (0, 9)]
    # every gore bulges between its seams: it is the light that says so, not more triangles
    for k in range(n):
        points, normals = [], []
        for i, (r, z) in enumerate(profile):
            (r0, z0), (r1, z1) = profile[max(i - 1, 0)], profile[min(i + 1, len(profile) - 1)]
            rise, run = r0 - r1, z1 - z0
            for side_ in (0, 1):
                t, lean = (k + side_) / n * math.tau, (k + side_ + (side_ - 0.5) * 0.9) / n * math.tau
                points.append((r * math.cos(t), r * math.sin(t), z))
                normals.append(Vector((run * math.cos(lean), run * math.sin(lean), rise)).normalized())
        tint = (PAINT, cream, PAINT, sun)[k % 4]
        for part, colour, spans in ((PAINT, BODY, range(9)),) if tint == PAINT else ((STILL, tint, range(9)),):
            add(points, [(2 * i, 2 * i + 1, 2 * i + 3, 2 * i + 2) for i in spans], part, colour, normals=normals)
    lathe((0, 0, 0), [(1.1, -5.5), (1.35, -4.7)], 10, STILL, sun)
    ring = lambda r, z: [(r * math.cos(t), r * math.sin(t), z) for t in ((k + 0.5) / 8 * math.tau for k in range(8))]      # noqa: E731
    loft([ring(0.85, -9), ring(1.02, -7.75)], on(basket), lambda p, c: blend("7d5530", wicker, (p.z + 9) / 1.2))
    loft([ring(1.1, -7.8), ring(1.1, -7.6), ring(0.88, -7.58)], on(basket), "6d452a", crease=40)
    add(ring(0.88, -7.58), [tuple(range(8))], on(basket), "3f2d20", shades=False)
    for s in (-1, 1):
        for q in (-1, 1):
            hung = on(lambda p: basket if p.z < -6 else 0)
            beam((s * 0.7, q * 0.7, -7.65), (s * 0.85, q * 0.85, -4.9), 0.045, hung, "5b5148")
    box((0, 0, -6.45), (0.7, 0.3, 0.22), on(basket), METAL, sides="NSEW")
    burn = on(lambda p: flame if p.z > -5.9 else basket, LAMP)
    lathe((0, 0, 0), [(0.16, -6.25), (0.34, -5.75), (0, -4.95)], 5, burn, lambda p, c: "f5a53c" if p.z > -5.6 else "ffe9b0")
    for x, y, tint in ((-0.38, 0.25, "b5473f"), (0.35, -0.2, "3f6fa3")):
        lathe((x, y, 0), [(0.3, -7.7), (0.23, -7.0)], 5, on(basket), tint, ends=(0, 1))
        ball((x, y, -6.8), (0.2, 0.2, 0.22), 9, on(basket), "d8a585")


# ---- a cow

def cow():
    """A Holstein that grazes."""
    white, black, pink, hoof = "d8d4ca", "38363a", "cf9588", "4b4541"
    neck = joint((0, 0.72, 1.08), (0.07, 0, 0.09), 0.15)
    head = joint((0, 1.2, 0.62), (0.1, 0.05, 0.12), 0.3, 0.2, hangs=neck)
    ear = joint((0.09, 1.2, 0.68), (0, 0.45, 0.2), 0.8, hangs=head)
    tail = joint((0, -1.0, 1.28), (0, 0.22, 0), 0.4)
    tuft = joint((0, -1.12, 0.85), (0, 0.4, 0), 0.4, -0.16, hangs=tail)
    # the body: from the tail, the panels of its spots, counted round from the top by the east
    spots, n = {(i, k % 12) for i, held in enumerate(((7, 8, 9, 10), (7, 8, 9), (11, 0, 1, 2), (11, 0, 1, 2, 3), (7, 8, 9), (8, 9, 10))) for k in held}, 12
    rings = [around(y, 0, z, w, h, n, square=0.8) for y, z, w, h in ((-1.06, 1.14, 0.17, 0.2), (-0.98, 1.09, 0.29, 0.32), (-0.68, 1.04, 0.36, 0.39), (-0.25, 0.98, 0.4, 0.44), (0.2, 0.98, 0.4, 0.44), (0.6, 1.05, 0.33, 0.39), (0.8, 1.08, 0.24, 0.3))]
    # a little out of line, and with their corners cut, so that no spot looks like a square
    points, faces, last = [Vector(p) + Vector((0, 0.16 * noise.noise(Vector(p) * 3.7) * (0 < i < len(rings) - 1), 0)) for i, ring in enumerate(rings) for p in ring], [], len(rings) - 2
    spotted = lambda i, k: (min(last, max(0, i)), k % n) in spots      # noqa: E731
    for i in range(last + 1):
        for k in range(n):
            f = [i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k]
            beside = [spotted(i, k - 1), spotted(i - 1, k), spotted(i, k + 1), spotted(i + 1, k)]
            corner = next((c for c in range(4) if not (beside[c] or beside[c - 3]) and beside[c - 2] and beside[c - 1]), None) if spotted(i, k) else None
            if corner is None:
                faces.append((f, STILL, black if spotted(i, k) else white))
            else:
                a, b, c, d = f[corner:] + f[:corner]
                faces += [((a, b, d), STILL, white), ((b, c, d), STILL, black)]
    sheet(points, [*faces, (tuple(range(n))[::-1], STILL, white), (tuple(range(len(points) - n, len(points))), STILL, black)], 80)
    tube([(0, 0.5, 1.12, 0.3), (0, 0.84, 1.05, 0.27), (0, 1.08, 0.83, 0.195), (0, 1.24, 0.6, 0.14)], 7, on(lambda p: neck if p.y > 0.66 else 0), black, ends=(0, 0), flat=0.8, up=(1, 0, 0))
    tube([(0, 1.17, 0.76, 0.1), (0, 1.26, 0.6, 0.165), (0, 1.35, 0.4, 0.135), (0, 1.41, 0.2, 0.095), (0, 1.42, 0.12, 0.115), (0, 1.42, 0.05, 0.085)], 6, on(head), lambda p, c: pink if c.z < 0.17 else white if c.y + 0.45 * c.z > 1.5 and abs(c.x) < 0.07 else black, up=(1, 0, 0))
    for s in (-1, 1):
        tube([(s * 0.1, 1.2, 0.68, 0.035), (s * 0.24, 1.17, 0.72, 0.08), (s * 0.37, 1.14, 0.66, 0)], 4, on(ear if s > 0 else head), black, ends=(0, 0), flat=0.5, up=(0, 1, 0))
        for y, d, thick in ((-0.74, -0.05, 0.16), (0.56, 0.02, 0.125)):
            tube([(s * 0.2, y, 0.86, thick), (s * 0.22, y + d, 0.45, 0.075), (s * 0.22, y, 0.1, 0.055), (s * 0.22, y, 0, 0.075)], 4, STILL, lambda p, c: hoof if c.z < 0.1 else white, ends=(0, 0), up=(0, 1, 0))
    ball((0, -0.52, 0.56), (0.17, 0.2, 0.13), 7, STILL, pink)
    tube([(0, -1.02, 1.29, 0.05), (0, -1.12, 0.85, 0.028), (0, -1.12, 0.68, 0.06), (0, -1.12, 0.5, 0)], 3, on(lambda p: tuft if p.z < 0.84 else tail), lambda p, c: black if c.z < 0.8 else white, ends=(0, 0), up=(1, 0, 0))


# ---- the file

def written(out, makers, limits, flying=(), most=LIMIT_BYTES):
    """The models of `limits` (the most triangles of each), made by the functions of their name, in one file with their joints."""
    vars(scenery).update(LIMITS=limits, FLYING=flying)
    models, tail = [], []
    print("name       tris  vert   height    wide    deep   hub")
    for k, name in enumerate(limits):
        for kept in (pieces, joints, sharers):
            kept.clear()
        turns = makers[name]()
        # in an order of their own: the hull of a ball comes in any
        for i, (corners, normals, part, colours, *rest) in enumerate(pieces):
            first = min(range(3), key=lambda c: tuple(corners[c]))
            pieces[i] = (*([three[(first + c) % 3] for c in range(3)] for three in (corners, normals)), part, [colours[(first + c) % 3] for c in range(3)], *rest)
        pieces.sort(key=lambda t: (t[5], *(tuple(p) for p in t[0])))
        table, vertices, order = packed(name, pieces, *(turns or ((0, 0, 0), 0)))
        half, vertices = struct.unpack_from("<f", table, 16)[0], bytearray(vertices)
        for i in range(0, len(vertices), 16):
            *p, part = struct.unpack_from("<3hH", vertices, i)
            number, part = divmod(part, 32)
            if number > 16:
                number = sharers[number - 17](Vector(p) / 32767 * half)
            struct.pack_into("<H", vertices, i + 6, part)
            vertices[i + 11] = number
        models.append((table, bytes(vertices), order))
        tail += [struct.pack("<2H12f", k, i + 1, *values) for i, values in enumerate(joints)]
    data = struct.pack("<6s3H", b"BMLSCN", 1, len(models), len(tail)) + b"".join(b"".join(column) for column in zip(*models)) + b"".join(tail)
    small = zlib.compress(data, 9)
    print(f"{len(models)} models, {len(tail)} joints, {len(data)} bytes, {len(small)} deflated")
    assert len(small) <= most
    Path(out).write_bytes(small)


if __name__ == "__main__":
    written(sys.argv[sys.argv.index("--") + 1], globals(), LIMITS, FLYING)
