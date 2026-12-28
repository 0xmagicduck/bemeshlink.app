"""Gestures of the people, computed: a pose is a dict of channels (where the hips, hands and feet are, how the back bends),
a clip moves the channels in time, and an exact two-bone solver turns them into the turn of every bone. So hands land on the
keyboard and feet stay on the floor on every body. Only the walks come from recorded clips
(Mesh2Motion, CC0), brought to the body bone by bone and corrected the same way.

Axes of a person: x to its left, y up, z forward. Angles of a pose, degrees: (nod forward, turn left, lean to the right)."""
import numpy as np

FPS = 30
SIDES = (("l", 1), ("r", -1))
FINGERS = ("index", "middle", "ring", "pinky", "thumb")
THUMB = 16                      # degrees the thumb comes closer to the hand than in the A pose


# ------------------------------------------------------------------------------------------- quaternions (x, y, z, w)

def mul(a, b):
    ax, ay, az, aw = np.moveaxis(a, -1, 0)
    bx, by, bz, bw = np.moveaxis(b, -1, 0)
    return np.stack([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz], -1)


def inv(q):
    return q * [-1, -1, -1, 1]


def rot(q, v):
    u, w = q[..., :3], q[..., 3:]
    t = 2 * np.cross(u, v)
    return v + w * t + np.cross(u, t)


def about(axis, deg):
    a = np.radians(np.asarray(deg, float))[..., None] / 2
    axis = np.asarray(axis, float)
    return np.concatenate([axis / np.linalg.norm(axis, axis=-1, keepdims=True) * np.sin(a), np.cos(a) * np.ones(np.broadcast_shapes(a.shape, axis.shape[:-1] + (1,)))], -1)


def angles(a):
    """(nod, turn, lean) in degrees to a rotation: turn first in the world, then nod, then lean."""
    a = np.asarray(a, float)
    return mul(about([0., 1, 0], a[..., 1]), mul(about([1., 0, 0], a[..., 0]), about([0., 0, 1], a[..., 2])))


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-9)


def frame(y, x):
    """The rotation whose y axis is y and whose x axis is as near x as can be."""
    y = unit(np.asarray(y, float))
    x = unit(np.broadcast_to(np.asarray(x, float), np.broadcast_shapes(y.shape, np.shape(x))) - y * (y * x).sum(-1, keepdims=True))
    z = np.cross(x, np.broadcast_to(y, x.shape))
    m = np.stack([x, np.broadcast_to(y, x.shape), z], -1)
    t = m[..., 0, 0] + m[..., 1, 1] + m[..., 2, 2]
    q = np.stack([1 + m[..., 0, 0] - m[..., 1, 1] - m[..., 2, 2], 1 - m[..., 0, 0] + m[..., 1, 1] - m[..., 2, 2], 1 - m[..., 0, 0] - m[..., 1, 1] + m[..., 2, 2], 1 + t], -1)
    k = np.argmax(q, -1)
    d = lambda i, j: m[..., i, j] - m[..., j, i]      # noqa: E731
    p = lambda i, j: m[..., i, j] + m[..., j, i]      # noqa: E731
    rows = np.stack([np.stack([q[..., 0], p(0, 1), p(0, 2), d(2, 1)], -1), np.stack([p(0, 1), q[..., 1], p(1, 2), d(0, 2)], -1), np.stack([p(0, 2), p(1, 2), q[..., 2], d(1, 0)], -1), np.stack([d(2, 1), d(0, 2), d(1, 0), q[..., 3]], -1)], -2)
    return unit(np.take_along_axis(rows, k[..., None, None], -2)[..., 0, :])


def slerp(a, b, t):
    t = np.asarray(t, float)[..., None]
    d = (a * b).sum(-1, keepdims=True)
    b, d = np.where(d < 0, -b, b), np.abs(np.clip(d, -1, 1))
    o = np.arccos(d)
    s = np.sin(o)
    near = s < 1e-4
    return unit(np.where(near, a * (1 - t) + b * t, (np.sin((1 - t) * o) * a + np.sin(t * o) * b) / np.where(near, 1, s)))


def ease(a, b, x):
    t = np.clip((np.asarray(x, float) - a) / (b - a), 0, 1)
    return t * t * t * (t * (6 * t - 15) + 10)


# --------------------------------------------------------------------------------------------------------------- body

class Rig:
    """The bones of a person and the solver."""

    def __init__(self, raw):
        self.bones, self.parent = list(raw["bones"]), list(raw["parent"])
        self.i = {n: k for k, n in enumerate(self.bones)}
        self.head, self.tail = np.array(raw["head"], float), np.array(raw["tail"], float)
        self.hand = {}
        for s, k in SIDES:
            h = {n: self.head[self.i[f"{n}_01_{s}"]] for n in FINGERS}
            w = self.head[self.i["hand_" + s]]
            self.hand[s] = {"along": unit(h["middle"] - w), "across": unit(h["index"] - h["pinky"]), "tips": {n: self.tail[self.i[f"{n}_03_{s}"]] for n in FINGERS}}
            self.hand[s]["rest"] = frame(self.hand[s]["along"], self.hand[s]["across"])
        self.leg = np.linalg.norm(self.head[self.i["thigh_l"]] - self.head[self.i["calf_l"]]) + np.linalg.norm(self.head[self.i["calf_l"]] - self.head[self.i["foot_l"]])

    def at(self, n):
        return self.head[self.i[n]]


class Motion:
    """World turns of the bones over n images, filled from the hips outwards."""

    def __init__(self, rig, n):
        self.rig, self.n, self.G, self.P, self.size = rig, n, {}, {}, {}
        self.G["Root"] = np.tile([0., 0, 0, 1], (n, 1))
        self.P["Root"] = np.tile(rig.at("Root"), (n, 1))

    def up(self, b):
        return self.rig.bones[self.rig.parent[self.rig.i[b]]]

    def g(self, b):
        if b not in self.G:
            self.G[b] = self.g(self.up(b))
        return self.G[b]

    def p(self, b):
        if b not in self.P:
            u = self.up(b)
            self.P[b] = self.p(u) + rot(self.g(u), self.rig.at(b) - self.rig.at(u))
        return self.P[b]

    def limb(self, upper, lower, end, target, pole):
        """Two bones to a target; the middle joint points to `pole` (a direction)."""
        r = self.rig
        a, (A, B, C) = self.p(upper), (r.at(b) for b in (upper, lower, end))
        l1, l2 = np.linalg.norm(B - A), np.linalg.norm(C - B)
        d = target - a
        far = np.linalg.norm(d, axis=1, keepdims=True)
        way = d / far
        soft = (l1 + l2) * .998
        far = np.where(far > soft * .985, soft * (1 - .015 * np.exp(-(far / soft - .985) / .015)), far)      # a limb never snaps straight
        x = (l1 * l1 - l2 * l2 + far * far) / (2 * far)
        h = np.sqrt(np.maximum(l1 * l1 - x * x, 0))
        side = unit(pole - way * (pole * way).sum(1, keepdims=True))
        mid = a + way * x + side * h
        end_ = a + way * far
        hinge = np.cross(side, way)
        rest = np.array([1., 0, 0]) if upper.startswith("thigh") else unit(np.cross(B - A, C - B))
        self.G[upper] = mul(frame(mid - a, hinge), inv(frame(B - A, rest)))
        self.G[lower] = mul(frame(end_ - mid, hinge), inv(frame(C - B, rest)))
        self.P[lower], self.P[end] = mid, end_

    def twist(self):
        """Half of the turn of a hand is in the forearm."""
        for s, _ in SIDES:
            low, hand = self.g("lowerarm_" + s), self.g("hand_" + s)
            axis = unit(self.rig.at("hand_" + s) - self.rig.at("lowerarm_" + s))
            q = mul(inv(low), hand)
            t = np.concatenate([axis * (q[:, :3] * axis).sum(1, keepdims=True), q[:, 3:]], 1)
            t = unit(np.where(t[:, 3:] < 0, -t, t))
            self.G["lowerarm_twist_" + s] = mul(low, slerp(np.tile([0., 0, 0, 1], (self.n, 1)), t, np.full(self.n, .6)))

    def clip(self, name, loop, **extras):
        self.twist()
        turn = {}
        for b in self.G:
            if b != "Root" and b in self.rig.i:
                turn[b] = mul(inv(self.g(self.up(b))), self.G[b])
        hip = self.P["pelvis"] - self.rig.at("Root")
        out = {"name": name, "frames": self.n - 1, "turn": turn, "move": {"pelvis": hip}, "size": self.size, "extras": {"loop": loop, **extras}}
        if loop:
            for v in (*turn.values(), hip):
                v[-1] = v[0]
        return out


def solve(rig, ch):
    """Channels to bones. Hands are given by where the tips of the fingers go, feet by where the ball of the foot stands."""
    n = max(len(v) for v in ch.values())
    ch = {k: np.broadcast_to(v, (n, v.shape[-1])) for k, v in ch.items()}
    m = Motion(rig, n)
    m.P["pelvis"], m.G["pelvis"] = ch["hip"], angles(ch["pelvis"])
    back = ch["back"]
    m.G["spine_01"] = mul(m.G["pelvis"], angles(back * .30))
    m.G["spine_02"] = mul(m.G["spine_01"], angles(back * .35))
    m.G["spine_03"] = mul(m.G["spine_02"], angles(back * .35 + ch["chest"]))
    look = angles(ch["look"])
    m.G["neck_01"] = slerp(m.G["spine_03"], look, np.full(n, .45))
    m.G["head"] = look
    for s, k in SIDES:
        lift, fwd = ch["clav_" + s].T
        m.G["clavicle_" + s] = mul(m.G["spine_03"], mul(about([0., 0, 1], lift * k), about([0., 1, 0], -fwd * k)))
        q = mul(frame(ch["aim_" + s], ch["palm_" + s]), inv(rig.hand[s]["rest"]))
        m.G["hand_" + s] = q
        curl = ch["curl_" + s]                                    # index middle ring pinky thumb, then how far the fingers spread
        mean = 0
        w = rig.at("hand_" + s)
        for f, name in enumerate(FINGERS):
            axis = rig.hand[s]["across"]
            c = curl[:, f] * -k
            g = q
            tip = rot(q, rig.at(f"{name}_01_{s}") - w)
            if name == "thumb":
                axis = unit(np.cross(rig.hand[s]["along"], rig.hand[s]["across"]) * .55 + rig.hand[s]["along"] * -.35 * -k + rig.hand[s]["across"] * .35)
                g = mul(g, about(np.cross(rig.hand[s]["along"], rig.hand[s]["across"]), -THUMB))
            else:
                fan = (1.5 - f) * curl[:, 5] * -k
                g = mul(g, about(np.cross(rig.hand[s]["along"], rig.hand[s]["across"]), -fan * k))
            strike = ch["tap_" + s][:, f] * -k if "tap_" + s in ch else 0
            for j, part in ((1, .75), (2, 1.0), (3, .65)):
                b = f"{name}_0{j}_{s}"
                g = mul(g, about(axis, c * part))
                m.G[b] = mul(g, about(axis, strike)) if np.ndim(strike) else g
                end = rig.at(f"{name}_0{j + 1}_{s}") if j < 3 else rig.hand[s]["tips"][name]
                tip = tip + rot(g, end - rig.at(b))
            if name in ("index", "middle", "ring"):
                mean = mean + tip / 3
        m.limb("upperarm_" + s, "lowerarm_" + s, "hand_" + s, ch["hand_" + s] - mean, ch["elbow_" + s])
        ball, ankle = rig.at("ball_" + s), rig.at("foot_" + s)
        heel, yaw = ch["step_" + s].T
        foot = mul(about([0., 1, 0], yaw), about([1., 0, 0], heel))
        stand = ch["foot_" + s] + [0, ball[1], 0]
        m.limb("thigh_" + s, "calf_" + s, "foot_" + s, stand + rot(foot, ankle - ball), ch["knee_" + s])
        m.G["foot_" + s] = foot
        m.G["ball_" + s] = mul(about([0., 1, 0], yaw), about([1., 0, 0], np.maximum(heel, 0) * .12))
    return m


# ------------------------------------------------------------------------------------------------------------- poses

def wave(n, rng, amp, parts=3):
    """Slow drift that closes on itself: 0 at both ends of a loop."""
    t = np.arange(n) / (n - 1) * 2 * np.pi
    v = sum(np.sin(h * t + rng.uniform(0, 6.28)) / h for h in range(1, parts + 1))
    v = v - v[0]
    return v / max(np.abs(v).max(), 1e-9) * amp


def drift(n, rng, amp, parts=3):
    return np.stack([wave(n, rng, a, parts) for a in amp], 1)


def pulse(n, at, wide, high=1.0):
    """A bump at an image of a loop."""
    d = (np.arange(n) - at + (n - 1) / 2) % (n - 1) - (n - 1) / 2
    v = high * np.exp(-(d / wide) ** 2)
    v[-1] = v[0]
    return v


def through(n, keys):
    """A smooth curve through (time 0..1, value) without overshoot, at rest at both ends."""
    t, v = np.array([k[0] for k in keys], float), np.array([np.atleast_1d(k[1]) for k in keys], float)
    if len(t) == 1:
        return np.repeat(v, n, 0)
    h, d = np.diff(t)[:, None], np.diff(v, axis=0) / np.diff(t)[:, None]
    m = np.zeros_like(v)
    a, b = d[:-1], d[1:]
    same = a * b > 0
    m[1:-1] = np.where(same, 2 * a * b / np.where(same, a + b, 1), 0)
    x = np.linspace(0, 1, n)
    i = np.clip(np.searchsorted(t, x, "right") - 1, 0, len(t) - 2)
    u = np.clip((x - t[i]) / h[i, 0], 0, 1)[:, None]
    return v[i] * (1 + 2 * u) * (1 - u) ** 2 + m[i] * h[i] * u * (1 - u) ** 2 + v[i + 1] * u * u * (3 - 2 * u) + m[i + 1] * h[i] * u * u * (u - 1)


def keyed(n, start, keys, end):
    """Channels from the pose `start` to the pose `end` through keys [(time, {channel: value})]."""
    out = {}
    for c in start:
        out[c] = through(n, [(0, start[c]), *((t, k[c]) for t, k in keys if c in k), (1, end[c])])
    return out


def strides(ch, s, moves, n):
    """Feet lift to change place: moves = [(from, to, high)] in time 0..1."""
    x = np.linspace(0, 1, n)
    f, st = ch["foot_" + s].copy(), ch["step_" + s].copy()
    for a, b, high in moves:
        u = np.clip((x - a) / (b - a), 0, 1)
        f[:, 1] += high * np.sin(np.pi * u)
        st[:, 0] += 480 * high * np.sin(np.pi * u) * (1 - .6 * u)
    return {**ch, "foot_" + s: f, "step_" + s: st}


RELAX = [16, 20, 24, 28, 12, 2]


class Person:
    """The poses and the clips of one person. man: the manner (see people.PRESETS), work: the furniture (layout.json)."""

    def __init__(self, rig, man, work, seed):
        self.rig, self.man, self.work, self.rng = rig, man, work, np.random.default_rng(seed)
        self.seat_hip = work["seat"] + .10
        self.arm = {s: (np.linalg.norm(rig.at("lowerarm_" + s) - rig.at("upperarm_" + s)) + np.linalg.norm(rig.at("hand_" + s) - rig.at("lowerarm_" + s)), np.linalg.norm(rig.hand[s]["tips"]["middle"] - rig.at("hand_" + s))) for s, _ in SIDES}

    # poses: dicts of channels, each a plain array

    def stand(self):
        r, m = self.rig, self.man
        w = m.get("stance", .095)
        out = {"hip": np.array([.012, r.at("pelvis")[1] - .009, -.004]), "pelvis": np.array([2., 0, 1.8]), "back": np.array([m.get("hunch", 4), 0, -3.2]), "chest": np.zeros(3), "look": np.array([3., 0, m.get("tilt", 1.5)])}
        for s, k in SIDES:
            free = k < 0                                              # the weight is on the left leg
            out["foot_" + s] = np.array([k * (w + .015 * free), 0, .10 + .035 * free])
            out["step_" + s] = np.array([0, k * (9 + 6 * free)])
            out["knee_" + s] = np.array([k * .12, 0, 1])
            out["clav_" + s] = np.array([-1.5, 0])
            long, hand = self.arm[s]
            shoulder = r.at("upperarm_" + s) - [0, .018, 0]
            out["aim_" + s] = np.array([k * -.06, -1, .16])
            out["palm_" + s] = np.array([k * -.45, 0, 1])
            out["curl_" + s] = np.array(RELAX, float)
            out["hand_" + s] = shoulder + [k * m.get("arms", .016), -long * .985 - hand * .95, .045]
            out["elbow_" + s] = np.array([k * .12, 0, -1])
        return out

    def seated(self, hands="keys"):
        m = self.man
        out = {"hip": np.array([0, self.seat_hip, m.get("back_in_seat", -.05)]), "pelvis": np.array([-5., 0, 0]), "back": np.array([m.get("sit_nod", 12.), 0, 0]), "chest": np.zeros(3), "look": np.array([9., 0, m.get("tilt", 1.5)])}
        for s, k in SIDES:
            f = m["feet"][0 if k > 0 else 1]
            out["foot_" + s] = np.array(f[:3], float)
            out["step_" + s] = np.array([f[3], f[4]], float)
            out["knee_" + s] = np.array([k * m.get("knees", .2), 1, .6])
            out["clav_" + s] = np.array([0., 7])
            out["aim_" + s] = np.array([k * -.20, -.16, 1])
            out["palm_" + s] = np.array([-k, -.10, 0])
            out["curl_" + s] = np.array([24, 26, 27, 28, 14, 1], float)
            x, y, z = self.work["keys"]
            out["hand_" + s] = np.array([x + k * .068, y + .010, z])
            out["elbow_" + s] = np.array([k * m.get("elbows", .55), -.75, -.55])
        for c, v in m.get("rest", {}).items() if hands == "rest" else ():
            out[c] = np.array(v, float)
        return out

    def held(self):
        """Standing, a letter in the right hand in front of the belt."""
        out = self.stand()
        sh = self.rig.at("upperarm_r")
        out["hand_r"] = np.array([-.13, sh[1] - .265, .30])
        out["aim_r"] = np.array([.42, .10, .9])
        out["palm_r"] = np.array([.25, .95, .05])
        out["curl_r"] = np.array([34, 46, 54, 60, 6, 0], float)
        out["elbow_r"] = np.array([-.45, -.75, -.6])
        return out

    # clips

    def breathe(self, ch, n, every=4.2, much=1.0):
        t = np.arange(n) / (n - 1)
        b = np.sin(t * 2 * np.pi * max(1, round((n - 1) / FPS / every))) * much
        ch["chest"] = ch["chest"] + np.stack([-1.1 * b, 0 * b, 0 * b], 1)
        for s, _ in SIDES:
            ch["clav_" + s] = ch["clav_" + s] + np.stack([1.2 * b, 0 * b], 1)
        return ch

    def loop(self, pose, n, sway=1.0):
        rng = self.rng
        ch = {k: np.repeat(v[None], n, 0) for k, v in pose.items()}
        ch["look"] = ch["look"] + drift(n, rng, (1.6 * sway, 3.0 * sway, 1.0 * sway))
        ch["back"] = ch["back"] + drift(n, rng, (1.1 * sway, 1.3 * sway, 1.0 * sway), 2)
        return self.breathe(ch, n)

    def seat(self, n):
        ch = self.loop(self.seated("rest"), n, self.man.get("lively", 1))
        ch["hip"] = ch["hip"] + drift(n, self.rng, (.004, 0, .003), 2)
        glance = pulse(n, n * .55, n * .09, 1)
        ch["look"] = ch["look"] + glance[:, None] * np.array(self.man.get("glance", (4, 16, 0)))
        for s, _ in SIDES:
            ch["curl_" + s] = ch["curl_" + s] + drift(n, self.rng, (4, 5, 5, 5, 2, 0), 3)
        return ch

    def typing(self, n):
        rng, man = self.rng, self.man
        ch = self.loop(self.seated(), n, .7)
        rate = man.get("keys_per_s", 5.5)
        strikes = {s: np.zeros((n, 5)) for s, _ in SIDES}
        pauses = [(rng.uniform(.30, .42), .06), (rng.uniform(.72, .85), .05)]
        i, last = 0.0, None
        while i < n - 1:
            t = i / (n - 1)
            if all(abs(t - a) > b for a, b in pauses):
                s = "l" if rng.random() < .5 else "r"
                f = rng.choice(5, p=[.36, .26, .16, .10, .12])
                if (s, f) != last:
                    strikes[s][:, f] += pulse(n, i, 1.5, rng.uniform(11, 17))
                last = (s, f)
            i += FPS / rate * rng.uniform(.6, 1.5)
        for s, k in SIDES:
            ch["tap_" + s] = strikes[s]
            path = drift(n, rng, (.022, .003, .012), 4)
            ch["hand_" + s] = ch["hand_" + s] + path
            ch["hand_" + s][:, 1] += strikes[s].sum(1) * -.00022 + .004
            ch["curl_" + s] = ch["curl_" + s] + drift(n, rng, (3, 3, 3, 3, 1, 0), 3)
        down = sum(pulse(n, a * n, n * .05) for a, _ in pauses[:1])
        ch["look"] = ch["look"] + down[:, None] * [17, 0, 0] + pulse(n, pauses[1][0] * n, n * .05)[:, None] * [2, -4, 0]
        return ch

    def writing(self, n):
        """Left-handed: the letter lies to the left of the keyboard."""
        x, y, z = self.work["letter"]
        pose = self.seated()
        pose.update(back=pose["back"] + [5, -5, -2], hip=pose["hip"] + [0, 0, .045], pelvis=pose["pelvis"] + [2, -2, 0], look=np.array([36., 24, 6]), clav_l=np.array([1., 10]))
        pose.update(hand_l=np.array([x + .045, y + .014, z]), aim_l=np.array([-.55, -.30, .78]), palm_l=np.array([-.93, .30, .05]), curl_l=np.array([39, 47, 56, 62, 10, 0.]), elbow_l=np.array([.75, -.55, -.6]))
        pose.update(hand_r=np.array([x - .10, y + .009, z - .085]), aim_r=np.array([.66, -.03, .72]), palm_r=np.array([.75, .05, -.65]), curl_r=np.array([10, 12, 15, 19, 10, -2.]), elbow_r=np.array([-.8, -.6, -.4]))
        ch = self.loop(pose, n, .6)
        t = np.arange(n) / (n - 1)
        lines = 3
        u = (t * lines) % 1
        u[-1] = 0
        along = np.where(u < .86, u / .86, 1 - ease(.86, 1, u))
        row = np.floor(t * lines - 1e-9)
        row[0] = row[-1] = 0
        row = row + ease(.86, 1, u) * (row < lines - 1) - ease(.86, 1, u) * (row == lines - 1) * (lines - 1)
        busy = ease(0, .04, u) * (1 - ease(.82, .86, u))
        scribble = np.stack([.0022 * np.sin(t * 2 * np.pi * 21) + 0 * t, .006 * (u > .86) * np.sin(np.pi * np.clip((u - .86) / .14, 0, 1)), .0034 * np.sin(t * 2 * np.pi * 29)], 1) * np.stack([busy, 1 + 0 * t, busy], 1)
        ch["nib"] = self.work["letter"] + np.stack([.055 - .095 * along, 0 * t + .001, -.012 - .013 * row], 1) + scribble
        ch["look"] = ch["look"] + np.stack([0 * t, 3 - 6 * along, 0 * t], 1)
        return ch

    def reading(self, n):
        x, y, z = self.work["letter"]
        pose = self.seated("rest")
        pose.update(back=pose["back"] + [4, 2, -2], look=np.array([33., 26, self.man.get("tilt", 1.5) + 3]))
        pose.update(hand_l=np.array([x + .085, y + .009, z - .02]), aim_l=np.array([-.42, -.03, .9]), palm_l=np.array([-.93, -.05, -.40]), curl_l=np.array([10, 12, 15, 19, 10, -2.]), elbow_l=np.array([.7, -.65, -.5]), clav_l=np.array([0., 9]))
        ch = self.loop(pose, n, .7)
        t = np.arange(n) / (n - 1)
        lines = (t * 5) % 1
        lines[-1] = 0
        scan = np.where(lines < .85, 2.6 - 5.2 * lines / .85, -2.6 + 5.2 * ease(.85, 1, lines))
        ch["look"] = ch["look"] + np.stack([wave(n, self.rng, 1.5, 2), scan, 0 * t], 1)
        ch["hand_l"] = ch["hand_l"] + np.stack([0 * t, 0 * t, -.018 * (ease(.1, .5, t) - ease(.86, .98, t))], 1)
        return ch

    def rise(self, n, sit, idle):
        w = .115
        lap = {}
        for s, k in SIDES:
            lap.update({"hand_" + s: np.array([k * .13, self.seat_hip + .105, .315]), "aim_" + s: np.array([k * -.12, -.35, 1]), "palm_" + s: np.array([-k * .95, -.15, .1]), "curl_" + s: np.array([20, 24, 28, 32, 14, 3.]), "elbow_" + s: np.array([k * .8, -.3, -.7])})
        high = idle["hip"][1]
        keys = [(.16, {"back": sit["back"] + [6, 0, 0], "look": sit["look"] * [.5, 1, 1]}),
                (.36, {**lap, "hip": np.array([0, self.seat_hip + .002, -.015]), "pelvis": np.array([9., 0, 0]), "back": np.array([22., 0, 0]), "look": np.array([14., 0, 0]), "foot_l": np.array([w, 0, .235]), "foot_r": np.array([-w, 0, .215]), "step_l": np.array([0, 8.]), "step_r": np.array([0, -8.])}),
                (.50, {**{k: v + ([0, .03, .02] if k.startswith("hand") else 0) for k, v in lap.items()}, "hip": np.array([0, self.seat_hip + .10, .045]), "pelvis": np.array([17., 0, 0]), "back": np.array([20., 0, 0]), "look": np.array([14., 0, 0])}),
                (.68, {"hip": np.array([.004, high - .10, .055]), "pelvis": np.array([9., 0, 0]), "back": np.array([11., 0, 0]), "look": np.array([8., 0, 0]), "foot_l": np.array([w, 0, .235]), "step_l": np.array([0, 8.])}),
                (.80, {"foot_r": np.array([-w, 0, .215]), "step_r": np.array([0, -8.]), "foot_l": idle["foot_l"], "step_l": idle["step_l"]}),
                (.86, {"hip": np.array([.014, high - .006, .016]), "back": idle["back"] + [2, 0, 0]})]
        out = keyed(n, sit, keys, idle)
        out = strides(out, "l", [(.14, .36, .022), (.68, .80, .030)], n)
        return strides(out, "r", [(.20, .36, .018), (.80, 1.0, .028)], n)

    def talking(self, n):
        ch = self.loop(self.stand(), n, 1.5)
        sh = self.rig.at("upperarm_r")[1]
        rest = self.stand()
        big = self.man.get("gesture", 1.0)
        up = {"r": {"hand_r": np.array([-.20 - .05 * big, sh - .22 + .05 * big, .34]), "aim_r": np.array([.25, .35, .9]), "palm_r": np.array([.85, .45, -.1]), "curl_r": np.array([14, 18, 24, 30, 6, 8.]), "elbow_r": np.array([-.55, -.8, -.4])},
              "l": {"hand_l": np.array([.19 + .04 * big, sh - .27 + .04 * big, .32]), "aim_l": np.array([-.30, .25, .9]), "palm_l": np.array([-.85, .45, -.1]), "curl_l": np.array([18, 22, 28, 34, 8, 6.]), "elbow_l": np.array([.55, -.8, -.4])}}
        t = np.arange(n) / (n - 1)
        for s, spans in (("r", [(.06, .16, .44, .56), (.62, .70, .84, .96)]), ("l", [(.24, .34, .46, .58), (.66, .75, .82, .93)])):
            on = sum(ease(a, b, t) - ease(c, d, t) for a, b, c, d in spans)
            for c, v in up[s].items():
                ch[c] = ch[c] + (v - rest[c]) * on[:, None]
            beat = np.sin(t * 2 * np.pi * self.man.get("beats", 9) + (0 if s == "r" else 1.1)) * on
            ch["hand_" + s] = ch["hand_" + s] + np.stack([.018 * wave(n, self.rng, 1, 3) * on, .020 * beat * big, .012 * beat], 1)
            ch["elbow_" + s] = ch["elbow_" + s] + 0
        ch["look"] = ch["look"] + np.stack([1.8 * np.sin(t * 2 * np.pi * 6) * (ease(.05, .2, t) - ease(.8, .95, t)), 0 * t, wave(n, self.rng, 2.2, 2)], 1)
        ch["back"] = ch["back"] + np.stack([1.5 * (ease(.1, .3, t) - ease(.7, .95, t)), wave(n, self.rng, 3.0, 2), 0 * t], 1)
        return ch

    def reach(self, n, contact, start, end, point):
        """The right hand goes to a point and comes back; the back helps."""
        near = np.array(point)
        there = {"hand_r": near, "aim_r": np.array([.10, .02, 1]), "palm_r": np.array([.35, .92, 0]), "elbow_r": np.array([-.4, -.9, -.2]), "back": self.stand()["back"] + [7, 9, 1], "clav_r": np.array([2., 9]), "hip": self.stand()["hip"] + [0, -.004, .018],
                 "look": np.array([16., 3, 1])}
        way = {"hand_r": np.array([-.20, near[1] - .10, .30]), "aim_r": np.array([.2, .1, 1]), "palm_r": np.array([.45, .85, 0]), "elbow_r": np.array([-.5, -.8, -.4]), "look": np.array([14., 2, 1])}
        open_ = {"curl_r": np.array([10, 14, 20, 26, 2, 4.])}
        shut = {"curl_r": self.held()["curl_r"]}
        before, after = (open_, shut) if start["curl_r"][1] < 30 else (shut, open_)
        return keyed(n, start, [(contact * .50, {**way, **before}), (contact * .94, {**there, **before}), (contact * 1.10, {**there, **after}), (contact + (1 - contact) * .5, way if end["curl_r"][1] < 30 else {})], end)

    def waving(self, n):
        a = self.idle0
        sh = self.rig.at("upperarm_r")
        up = {"hand_r": np.array([sh[0] - .17, sh[1] + .30, .21]), "aim_r": np.array([-.12, 1, .10]), "palm_r": np.array([.95, .1, -.12]), "curl_r": np.array([8, 9, 12, 15, 5, 9.]), "elbow_r": np.array([-.75, -.8, .0]), "clav_r": np.array([7., 3]), "look": np.array([0., 0, -3]), "back": a["back"] + [-1, 0, 1.5]}
        mid = {"hand_r": np.array([sh[0] - .16, sh[1] - .16, .34]), "aim_r": np.array([-.05, .5, .8]), "elbow_r": np.array([-.6, -.8, -.4])}
        ch = keyed(n, a, [(.14, mid), (.30, up), (.74, up), (.88, mid)], a)
        t = np.linspace(0, 1, n)
        on = ease(.24, .34, t) - ease(.68, .78, t)
        w = np.sin((t - .24) * 2 * np.pi * self.man.get("waves", 6)) * on
        ch["hand_r"] = ch["hand_r"] + np.stack([.055 * w, -.012 * np.abs(w), 0 * w], 1)
        ch["aim_r"] = ch["aim_r"] + np.stack([.30 * w, 0 * w, 0 * w], 1)
        return self.breathe(ch, n, 9, .5)


    def bring(self, pose, place, to):
        """The pose with the right (or left) hand moved so that what it holds, at `place` of the hand in the A pose, is at a point."""
        s = place[0]
        for _ in range(4):
            m = solve(self.rig, {c: v[None] for c, v in pose.items()})
            pose = {**pose, "hand_" + s: pose["hand_" + s] + to(m) - (m.p("hand_" + s) + rot(m.g("hand_" + s), place[1] - self.rig.at("hand_" + s)))[0]}
        return pose

    def receiving(self, n, start, end, given, hold, s):
        """Seated: up to the face, the hand `s` to the letter somebody standing gives, then down to the place where it is read."""
        k = 1 if s == "l" else -1
        sit, side = self.seated("rest"), np.sign(given[0])
        look = np.array([-20., 52 * side, 3 * side])
        lean = {"back": sit["back"] + [5, 16 * side, 11 * side], "clav_" + s: np.array([6., 17]), "hip": sit["hip"] + [.015 * side, 0, .01]}
        there = self.bring({**sit, **lean, "look": look * [.6, 1, 1], "hand_" + s: np.array(given), "aim_" + s: unit(np.array([.85 * k, .22, .55])), "palm_" + s: np.array([-.25 * k, .93, .1]), "elbow_" + s: np.array([.45 * k, -.85, -.35]), "curl_" + s: np.array([10, 14, 20, 26, 2, 4.])}, (s, hold), lambda m: np.array(given))
        x, y, z = self.work["letter"]
        low = self.bring({**sit, "back": sit["back"] + [5, 4 if s == "l" else 12, -2], "look": np.array([30., 24, 2]), "clav_" + s: np.array([1., 10 + 5 * (s == "r")]), "hand_" + s: np.array([x, y, z]), "aim_" + s: np.array([.42 if s == "r" else -.35, -.22, .9]), "palm_" + s: np.array([-.75 * k, .55, .15]),
                          "elbow_" + s: np.array([.6 * k, -.7, -.45]), "curl_" + s: np.array([30, 40, 48, 54, 4, 0.])}, (s, hold), lambda m: np.array([x, y + .012, z]))
        mid = {"hand_" + s: there["hand_" + s] * [.45, 1, .6] + [.10 * k, -.10, .16], "aim_" + s: np.array([.45 * k, .15, .85]), "palm_" + s: np.array([-.5 * k, .85, .1])}
        arm = [c + s for c in ("hand_", "aim_", "palm_", "elbow_", "curl_", "clav_")]
        shut = {"curl_" + s: np.array([34, 46, 54, 60, 6, 0.])}
        grasp = self.bring({**there, **shut}, (s, hold), lambda m: np.array(given))      # a hand is placed by its fingertips: closed, it would move on
        take = lambda pose, *more: {c: pose[c] for c in (*arm, *more)}      # noqa: E731
        keys = [(.10, {"look": look, "back": sit["back"] + [-3, 4 * side, 1 * side]}), (.20, {**mid, "curl_" + s: there["curl_" + s]}), (.36, {**take(there, "back", "hip"), "look": there["look"]}), (.42, {**take(grasp, "back", "hip"), "look": look}),
                (.58, {**mid, **shut, "look": look * [.2, .6, 1], "back": sit["back"] + [1, 4 * side, 0]}), (.76, {**take(low, "back"), "look": low["look"], "hip": sit["hip"]}), (.80, {**take(low, "back"), "curl_" + s: np.array([14, 18, 24, 30, 2, 3.]), "look": low["look"]})]
        ch = keyed(n, start, keys, end)
        if s == "r":                                            # the other hand joins the letter once it lies there
            for c in (c[:-1] + "l" for c in arm):
                a, b = start[c], end[c]
                ch[c] = through(n, [(0, a), (.64, a), (.94, b), (1, b)])
            ch["hand_l"][:, 1] += .05 * np.sin(np.pi * np.clip((np.linspace(0, 1, n) - .64) / .30, 0, 1))
        return ch

    def calling(self, sit, ear, hold):
        """The pose of somebody on the telephone: the handset between the ear and the mouth, in the right hand. The fingers cross it aslant,
        so the wrist stays nearly straight and the elbow under the shoulder: held higher, it tears the clothes under the arm."""
        pose = {**sit, "back": sit["back"] + [-3, -2, 3], "look": np.array([4., -3, 5]), "clav_r": np.array([4., 5]), "hand_r": ear + 0, "aim_r": np.array([.04, .95, -.23]), "palm_r": np.array([-.18, -.23, -.92]), "elbow_r": np.array([-.60, -.80, .30]), "curl_r": np.array([36, 40, 44, 48, 16, 3.])}
        return self.bring(pose, ("r", hold), lambda m: (m.p("head") + rot(m.g("head"), ear - self.rig.at("head")))[0])

    def lifting(self, n, sit, call, hold, contact):
        """From the desk to the ear: the hand comes from above, across the handset that lies there."""
        x, y, z = self.work["phone"]
        grab = self.bring({**sit, "hand_r": np.array([x, y, z]), "aim_r": np.array([.15, -.16, .98]), "palm_r": np.array([.99, .03, -.16]), "elbow_r": np.array([-.75, -.6, -.35]), "curl_r": np.array([22, 26, 30, 34, 8, 5.]), "back": sit["back"] + [13, -16, 6], "look": np.array([28., -42, 1]), "clav_r": np.array([1., 19])}, ("r", hold), lambda m: np.array([x, y, z]))
        shut = {"curl_r": call["curl_r"]}
        over = {**grab, "hand_r": grab["hand_r"] + [.02, .075, -.03], "aim_r": np.array([-.05, -.10, .98])}
        way = {"hand_r": call["hand_r"] * .55 + grab["hand_r"] * .45 + [-.03, .02, .10], "aim_r": np.array([.25, .55, .8]), "palm_r": np.array([.75, .35, -.55]), "elbow_r": np.array([-.7, -.75, -.1]), **shut}
        pick = lambda pose, *names: {c: pose[c] for c in names}      # noqa: E731
        arm = ("hand_r", "aim_r", "palm_r", "elbow_r", "clav_r")
        return keyed(n, sit, [(contact * .62, {**pick(over, *arm, "curl_r"), "look": grab["look"]}), (contact, {**pick(grab, *arm, "curl_r", "back", "look")}), (contact + .07, {**pick(grab, *arm), **shut}), (contact + (1 - contact) * .55, {**way, "look": call["look"] * .7 + grab["look"] * .3}), (.93, {**pick(call, *arm), **shut})], call)


# ---------------------------------------------------------------------------------------------------- recorded walks

def recorded(path):
    """The clip of a GLB file: per bone its rest place, and per image its turn from rest and its place (metres, y up)."""
    import bpy
    old, acts = set(bpy.data.objects), set(bpy.data.actions)
    bpy.context.scene.render.fps = FPS
    bpy.ops.import_scene.gltf(filepath=path)
    new = [o for o in bpy.data.objects if o not in old]
    arm = next(o for o in new if o.type == "ARMATURE")
    for o in new:
        if o is not arm:
            bpy.data.objects.remove(o)
    act = next(a for a in bpy.data.actions if a not in acts)
    arm.animation_data.action = act
    arm.animation_data.action_slot = act.slots[0]
    lo, hi = (int(round(x)) for x in act.frame_range)
    C = np.array([[1., 0, 0], [0, 0, 1], [0, -1, 0]])
    M = np.array(arm.matrix_world)
    rest = {b.name.lower(): M @ np.array(b.matrix_local) for b in arm.data.bones}
    seen = {k: [] for k in rest}
    for f in range(lo, hi + 1):
        bpy.context.scene.frame_set(f)
        for b in arm.pose.bones:
            seen[b.name.lower()].append(M @ np.array(b.matrix))
    plain = lambda m: m[..., :3, :3] / np.linalg.norm(m[..., :3, :3], axis=-2, keepdims=True)      # noqa: E731
    out = {"n": hi - lo + 1, "rest": {k: C @ m[:3, 3] for k, m in rest.items()}, "turn": {}, "place": {}}
    for k, v in seen.items():
        v = np.array(v)
        d = C @ (plain(v) @ plain(rest[k]).T) @ C.T
        out["turn"][k], out["place"][k] = frame(d[..., 1], d[..., 0]), v[:, :3, 3] @ C.T
    bpy.data.objects.remove(arm)
    for a in [a for a in bpy.data.actions if a not in acts]:
        bpy.data.actions.remove(a)
    return out


def follow(rig, src, frames):
    """A recorded clip on another body, closed on itself and resampled to a number of images."""
    names = {b.lower(): b for b in rig.bones}
    rest = src["rest"]
    n = src["n"]
    u = np.linspace(0, n - 1, frames + 1)
    i, f = np.minimum(u.astype(int), n - 2), None
    f = u - i
    m = Motion(rig, frames + 1)
    chain = {"upperarm": "lowerarm", "lowerarm": "hand", "thigh": "calf", "calf": "foot"}
    for low, b in names.items():
        if low not in rest or low == "root":
            continue
        base, s = low[:-2], low[-2:]
        A = np.array([0., 0, 0, 1])
        if base in chain:
            a, c = rig.at(names[chain[base] + s]) - rig.at(b), rest[chain[base] + s] - rest[low]
            a, c = unit(a), unit(c)
            axis = np.cross(a, c)
            A = about(axis, np.degrees(np.arccos(np.clip(a @ c, -1, 1)))) if np.linalg.norm(axis) > 1e-6 else A
        elif base == "hand" or base.split("_")[0] in FINGERS:
            h = lambda get, x: get(f"{x}_01{s}")      # noqa: E731
            tgt, sr = (lambda x: rig.at(names[x])), (lambda x: rest[x])
            to = lambda g: frame(unit(h(g, "middle") - g("hand" + s)), unit(h(g, "index") - h(g, "pinky")))      # noqa: E731
            A = mul(to(sr), inv(to(tgt)))
        q = src["turn"][low]
        m.G[b] = mul(slerp(q[i], q[i + 1], f), A)
    ratio = rig.leg / (np.linalg.norm(rest["thigh_l"] - rest["calf_l"]) + np.linalg.norm(rest["calf_l"] - rest["foot_l"]))
    p = (src["place"]["pelvis"] - rest["pelvis"]) * ratio
    p = p[i] * (1 - f[:, None]) + p[i + 1] * f[:, None]
    p = p - np.linspace(0, 1, frames + 1)[:, None] * (p[-1] - p[0])
    m.P["pelvis"] = p - p.mean(0) * [1, 0, 1] + rig.at("pelvis")
    return m


def tread(m, narrow):
    """Feet that stay where they are put: every planted foot goes back at one speed, on the floor. Returns that speed."""
    r, n = m.rig, m.n
    feet = {}
    for s, k in SIDES:
        ankle, ball = r.at("foot_" + s), r.at("ball_" + s)
        spots = [np.array([ankle[0], 0, ankle[2] - .045]), np.array([ball[0], 0, ball[2]]), np.array([ball[0], 0, ball[2] + .055])]
        a = m.p("foot_" + s).copy()
        # The knees keep their way; the feet come closer to the middle line.
        a[:, 0] = a[:, 0] - a[:, 0].mean() + k * narrow
        P = np.stack([a + rot(m.g("foot_" + s), q - ankle) for q in spots], 1)
        P[:, 2] = a + rot(m.g("foot_" + s), ball - ankle) + rot(m.g("ball_" + s), spots[2] - ball)
        low = P[:, :, 1].argmin(1)
        feet[s] = a, P, low, P[np.arange(n), low, 1]
    speeds = []
    for s, (a, P, low, y) in feet.items():
        dz = np.roll(P[:-1, :, 2], -1, 0) - P[:-1, :, 2]
        back = dz[np.arange(n - 1), low[:-1]]
        down = (y[:-1] < np.percentile(y, 4) + .031) & (back < 0)              # each foot on its own floor: a recording may lean
        speeds.append(np.median(-back[down]))
        feet[s] = a, P, low, y, down, back
    v = float(np.mean(speeds))
    slack = []
    for s, k in SIDES:
        a, P, low, y, down, back = feet[s]
        N = n - 1
        start = next(i for i in range(N) if down[i] and not down[i - 1])
        order = [(start + i) % N for i in range(N)]
        run = 0
        while run < N and (down[order[run]] or (run + 1 < N and down[order[run + 1]])):
            run += 1
        off = np.zeros((N, 2))
        z = np.cumsum([0] + [-v - back[i] for i in order[:run - 1]])
        z = z - z.mean()
        for j, i in enumerate(order[:run]):
            off[i] = -y[i], z[j]
        for j, i in enumerate(order[run:]):
            u = ease(0, 1, (j + 1) / (N - run + 1))
            off[i] = off[order[run - 1]] * (1 - u) + off[order[0]] * u
            high = max(off[i, 0] + y[i], .012 * np.sin(np.pi * (j + 1) / (N - run + 1)))
            off[i, 0] = .10 * (1 - np.exp(-high / .10)) - y[i]                       # a free foot swings low: this is an office, not a parade
        off = np.concatenate([off, off[:1]])
        a = a + np.stack([0 * off[:, 0], off[:, 0], off[:, 1]], 1)
        d = m.p("thigh_" + s) - a
        slack.append(np.sqrt(np.maximum((r.leg * .993) ** 2 - d[:, 0] ** 2 - d[:, 2] ** 2, 0)) - d[:, 1])
        feet[s] = a, m.g("foot_" + s), m.g("ball_" + s)
    # A recorded walk of another body bends the knees of this one: the hips go over the standing leg, as high as it lets them.
    high = np.min(slack, 0)[:-1]
    rise = high.min() + np.clip(high - high.min(), 0, .05)
    rise = sum(np.roll(rise, i) * w for i, w in zip(range(-3, 4), np.array([1, 3, 6, 7, 6, 3, 1]) / 27))
    rise = np.clip(rise - max((rise - high).max(), 0), -.07, .09)
    rise = np.append(rise, rise[0])
    m.P = {"Root": m.P["Root"], "pelvis": m.P["pelvis"] + rise[:, None] * [0, 1, 0]}
    for s, k in SIDES:
        a, q, toe = feet[s]
        m.limb("thigh_" + s, "calf_" + s, "foot_" + s, a, np.tile([k * .07, 0, 1.], (n, 1)))
        m.G["foot_" + s], m.G["ball_" + s] = q, toe
    return v * FPS


def walks(who, source):
    """walk and walk_carry, and their speed on the ground in m/s."""
    rig, man = who.rig, who.man
    frames = int(round(man.get("walk_s", 1.07) * FPS / 8)) * 8
    out = []
    for carry in (False, True):
        m = follow(rig, source, frames)
        n = m.n
        nod = man.get("hunch", 4) * .5 + 1.5
        for b, much in (("pelvis", 0), ("spine_01", .3), ("spine_02", .7), ("spine_03", 1.0)):          # the back keeps its play, but stands as this person does
            q = m.G[b]
            up = rot(mean(q), np.array([0, 1., 0]))
            m.G[b] = mul(about([1., 0, 0], np.full(n, nod * much + 1 - np.degrees(np.arctan2(up[2], up[1])))), slerp(np.tile(mean(q), (n, 1)), q, np.full(n, man.get("swing", .9))))
        look = angles(np.stack([4 + 1.2 * np.sin(np.linspace(0, 4 * np.pi, n) + .6), 0 * np.arange(n), np.full(n, man.get("tilt", 1.5) * .5)], 1))
        m.G["head"] = slerp(m.G["head"], look, np.full(n, .85))
        m.G["neck_01"] = slerp(m.G["spine_03"], m.G["head"], np.full(n, .5))
        for s, k in SIDES:
            m.G["clavicle_" + s] = slerp(m.G["spine_03"], m.G["clavicle_" + s], np.full(n, .5))
            for b in ("upperarm_", "lowerarm_"):
                q = m.G[b + s]
                m.G[b + s] = slerp(np.tile(mean(q), (n, 1)), q, np.full(n, man.get("arm_swing", .85)))
            axis = rig.hand[s]["across"]
            for f, name in enumerate(FINGERS[:4]):
                g = m.G["hand_" + s]
                for j, part in ((1, .75), (2, 1.0), (3, .65)):
                    g = mul(g, about(axis, np.full(n, RELAX[f] * part * -k)))
                    m.G[f"{name}_0{j}_{s}"] = g
            for j in (1, 2, 3):
                m.G[f"thumb_0{j}_{s}"] = m.G["hand_" + s]
        if carry:
            ch = who.held()
            rest = solve(rig, {c: v[None] for c, v in ch.items()})
            chest = m.p("spine_03") - m.p("spine_03").mean(0)
            t = np.linspace(0, 2 * np.pi, n)
            shift = rest.P["hand_r"] + chest * [.8, .7, .8] + np.stack([.006 * np.sin(t), .004 * np.sin(2 * t + 1), 0 * t], 1) + [0, m.p("spine_03")[:, 1].mean() - rest.p("spine_03")[0, 1], m.p("spine_03")[:, 2].mean() - rest.p("spine_03")[0, 2]]
            turn = about([1., 0, 0], 2.0 * np.sin(2 * t))
            m.limb("upperarm_r", "lowerarm_r", "hand_r", shift, np.tile(ch["elbow_r"], (n, 1)))
            m.G["hand_r"] = mul(turn, np.tile(rest.G["hand_r"], (n, 1)))
            for f in FINGERS:
                for j in (1, 2, 3):
                    m.G[f"{f}_0{j}_r"] = mul(turn, np.tile(rest.G[f"{f}_0{j}_r"], (n, 1)))
        m.P = {b: m.P[b] for b in ("Root", "pelvis")}
        speed = tread(m, man.get("track", .06))
        out.append(m.clip("walk_carry" if carry else "walk", True, speed=round(speed, 3)))
    return out


def mean(q):
    q = np.where((q * q[:1]).sum(1, keepdims=True) < 0, -q, q)
    return unit(q.mean(0))


# ------------------------------------------------------------------------------------------------------------- clips

def clips(raw, man, work, source, seat, seed, touch, visit, ear):
    """All the clips of a person. seat(motion) -> how high the lowest point of the seated body is; touch(motion, side) -> the
    same of a hand, per image; visit: where somebody stands who brings a letter; ear: the middle of a handset at the right ear."""
    rig = Rig(raw)
    who = Person(rig, man, work, seed)
    for _ in range(2):
        who.seat_hip += work["seat"] - .014 - seat(solve(rig, {c: v[None] for c, v in who.seated().items()}))
    tempo = man.get("tempo", 1.0)
    length = lambda s: max(2, int(round(s * tempo * FPS / 8))) * 8 + 1      # noqa: E731
    still = lambda s: int(round(s * FPS / 32)) * 32 + 1      # noqa: E731
    out = []
    idle, sit = who.loop(who.stand(), still(8.5), man.get("lively", 1)), who.seat(still(8.5))
    n = len(idle["hip"])
    shift = drift(n, who.rng, (.014, 0, .006), 2)
    idle["hip"] = idle["hip"] + shift
    idle["pelvis"] = idle["pelvis"] + np.stack([0 * shift[:, 0], 0 * shift[:, 0], shift[:, 0] * 90], 1)
    for s, _ in SIDES:
        idle["hand_" + s] = idle["hand_" + s] + shift * .8 + drift(n, who.rng, (.004, 0, .007), 3)
        idle["curl_" + s] = idle["curl_" + s] + drift(n, who.rng, (4, 5, 5, 5, 2, 0), 2)
    first = lambda ch: {c: v[0] for c, v in ch.items()}      # noqa: E731
    who.idle0, sit0 = first(idle), first(sit)
    loops = {"sit": sit, "type": who.typing(still(6.4)), "write": who.writing(still(8.5)), "read_sit": who.reading(still(6.4)), "idle": idle, "talk": who.talking(still(6.4))}
    pose = {**who.held(), "look": np.array([30., -7, 2]), "back": who.stand()["back"] + [3, 0, 0]}
    pose["hand_r"] = pose["hand_r"] + [.02, .055, .03]
    loops["read_stand"] = who.loop(pose, still(6.4), .6)
    t = np.linspace(0, 1, len(loops["read_stand"]["look"]))
    loops["read_stand"]["look"] = loops["read_stand"]["look"] + np.stack([0 * t, 2.2 * np.sin(t * 2 * np.pi * 4), 0 * t], 1)
    def lay(ch, sides, level=work["desk"] + .0005, still=True):
        """Hands down until the skin touches, in every image or (still=False) at the lowest: a hand that lies on the other one goes with it."""
        for _ in range(2):
            m = solve(rig, ch)
            for hands in sides:
                gap = np.min([touch(m, s) for s in hands], 0) - level
                for s in hands:
                    ch["hand_" + s] = ch["hand_" + s] - np.outer(gap if still else np.full(len(gap), gap.min()), [0, 1, 0])
    pair = man.get("rest", {})
    together = np.linalg.norm(np.subtract(pair["hand_l"], pair["hand_r"])[[0, 2]]) < .14 if pair else False
    lay(sit, ["lr"] if together else ["l", "r"])
    lay(loops["read_sit"], ["l", "r"])
    lay(loops["type"], ["l", "r"], work["keys"][1] - .002, False)
    sit0 = first(sit)
    nib = quill(rig, who)[0] - rig.at("hand_l")
    for ch in (loops["write"], loops["read_sit"]):
        for _ in range(16):                                                 # a short arm leans over the letter; then the nib goes to its line
            m = solve(rig, ch)
            if np.linalg.norm(m.p("hand_l") - m.p("upperarm_l"), axis=1).max() > who.arm["l"][0] * .955:
                ch["back"] = ch["back"] + [1.5, -1, 0]
            elif "nib" in ch:
                ch["hand_l"] = ch["hand_l"] + ch["nib"] - m.p("hand_l") - rot(m.g("hand_l"), nib)
    lay(loops["write"], ["r"])
    for name, ch in loops.items():
        out.append(solve(rig, ch).clip(name, True, pose="sit" if name in ("sit", "type", "write", "read_sit") else "stand"))
    pen = np.zeros((1, 3)) + 1
    next(c for c in out if c["name"] == "write")["size"]["pen"] = pen
    n = length(2.1)
    up = solve(rig, who.rise(n, sit0, who.idle0))
    out.append(up.clip("stand_up", False, clear=round(.46 * (n - 1) / FPS, 2)))
    n2 = length(2.2)
    u = np.linspace(0, 1, n2)
    back = 1 - (u * .85 + .15 * ease(0, 1, u))
    down = {c: np.stack([np.interp(back * (n - 1), np.arange(n), v[:, k]) for k in range(v.shape[1])], 1) for c, v in who.rise(n, sit0, who.idle0).items()}
    out.append(solve(rig, down).clip("sit_down", False, clear=round(.54 * (n2 - 1) / FPS, 2)))
    n = length(1.5)
    x = np.linspace(0, 1, n)
    ch = {c: np.repeat(v[None], n, 0) for c, v in who.idle0.items()}
    ch["look"] = ch["look"] + np.stack([man.get("nod", 13) * (np.exp(-((x - .27) / .095) ** 2) + .62 * np.exp(-((x - .58) / .095) ** 2)) - 2.5 * np.exp(-((x - .10) / .07) ** 2), 0 * x, 0 * x], 1)
    ch["back"] = ch["back"] + np.stack([1.6 * np.exp(-((x - .4) / .2) ** 2), 0 * x, 0 * x], 1)
    out.append(solve(rig, ch).clip("nod", False))
    point = (-.07, 1.13, .50)
    held, reached = {**who.held()}, []
    for name, start, end, contact in (("pick", who.idle0, held, .46), ("give", held, who.idle0, .50)):
        n = length(1.7)
        reached.append((name, solve(rig, who.reach(n, contact, start, end, point))))
        out.append(reached[-1][1].clip(name, False, contact=round(contact * (n - 1) / FPS, 3)))
    out.append(solve(rig, who.waving(length(2.6))).clip("wave", False))
    out += walks(who, source)

    # a letter given by somebody standing at the side of the desk: the hand on that side takes it
    x, z, a = visit[0], visit[1], np.radians(visit[2])
    place, turn = grip(rig, who)
    m = next(m for c, m in reached if c == "give")
    at = (m.p("hand_r") + rot(m.g("hand_r"), place - rig.at("hand_r")))[int(round(.50 * (m.n - 1)))]
    there = np.array([x + at[0] * np.cos(a) + at[2] * np.sin(a), at[1], z - at[0] * np.sin(a) + at[2] * np.cos(a)])
    s = "l" if there[0] > 0 else "r"
    n = length(3.1)
    end = first(loops["read_sit"])
    out.append(solve(rig, who.receiving(n, sit0, end, there, place * [-1 if s == "l" else 1, 1, 1], s)).clip("receive", False, contact=round(.42 * (n - 1) / FPS, 3), down=round(.78 * (n - 1) / FPS, 3), hold="hold_l" if s == "l" else "hold"))
    if man.get("phone", True):
        across, along = rig.hand["r"]["across"], rig.hand["r"]["along"]
        inside = rig.at("hand_r") * .30 + rig.at("middle_01_r") * .70 + np.cross(across, along) * .030
        call = who.calling(sit0, ear, inside)
        handset = frame(np.array([[-.10, .50, -.82]]), np.array([[.16, .82, .50]]))      # y from the mouth to the ear, x across it
        q = mul(rig.hand["r"]["rest"], mul(inv(frame(call["aim_r"][None], call["palm_r"][None])), handset))[0]      # seen from the hand
        n = still(6.4)
        ch = who.loop(call, n, .8)
        t = np.arange(n) / (n - 1)
        yes = sum(pulse(n, at * n, n * .022, high) for at, high in ((.20, 1), (.26, .7), (.63, 1), (.69, .6), (.75, .4)))
        ch["look"] = ch["look"] + yes[:, None] * [man.get("nod", 12) * .6, 0, 0]
        free = {"hand_l": sit0["hand_l"] + [.03, .075, .02], "aim_l": sit0["aim_l"] * [.8, 1, 1] + [0, .28, 0], "palm_l": sit0["palm_l"] * [1, 1, .5] + [0, .5, 0]}
        up = ease(.34, .42, t) - ease(.54, .62, t)
        for c, v in free.items():
            ch[c] = ch[c] + (v - sit0[c]) * up[:, None]
        for _ in range(3):                                      # the handset stays at the ear while the head moves
            m = solve(rig, ch)
            ch["hand_r"] = ch["hand_r"] + m.p("head") + rot(m.g("head"), ear - rig.at("head")) - m.p("hand_r") - rot(m.g("hand_r"), inside - rig.at("hand_r"))
        held = {"move": {"hold": (inside - rig.at("hand_r"))[None]}, "turn": {"hold": q[None]}}
        call0 = first(ch)
        phone = [solve(rig, ch).clip("call", True, pose="sit")]
        contact = .36
        n = length(1.9)
        lift = who.lifting(n, sit0, call0, inside, contact)
        phone.append(solve(rig, lift).clip("call_up", False, contact=round(contact * (n - 1) / FPS, 3)))
        phone.append(solve(rig, {c: v[::-1] for c, v in lift.items()}).clip("call_down", False, contact=round((1 - contact) * (n - 1) / FPS, 3)))
        for c in phone:
            for path, tracks in held.items():
                for bone, v in tracks.items():
                    c[path][bone] = np.repeat(v, c["frames"] + 1, 0)
        out += phone
    return out, who


def grip(rig, who):
    """Where the letter sits in the right hand and how it is turned: seen from the hand, whatever the gesture."""
    m = solve(rig, {c: v[None] for c, v in who.held().items()})
    thumb = m.p("thumb_03_r") + rot(m.g("thumb_03_r"), rig.hand["r"]["tips"]["thumb"] - rig.at("thumb_03_r"))
    index = m.p("index_03_r") + rot(m.g("index_03_r"), rig.hand["r"]["tips"]["index"] - rig.at("index_03_r"))
    up, face = unit(np.array([[.35, .62, .72]])), np.array([[-.05, .74, -.62]])
    q = frame(up, np.cross(up, face))
    centre = (thumb + index) / 2 + rot(q, np.array([.045, .055, 0]))
    hand = m.g("hand_r")
    return rig.at("hand_r") + rot(inv(hand), centre - m.p("hand_r"))[0], mul(inv(hand), q)[0]


def quill(rig, who):
    """The pen in the left hand, only seen while writing: its place, its way in the A pose."""
    m = solve(rig, {c: v[:1] for c, v in who.writing(9).items()})
    tips = {f: (m.p(f + "_03_l") + rot(m.g(f + "_03_l"), rig.hand["l"]["tips"][f] - rig.at(f + "_03_l")))[0] for f in ("thumb", "index", "middle")}
    hold = (tips["thumb"] + tips["index"]) / 2
    x, y, z = who.work["letter"]
    across, along = rig.hand["l"]["across"], rig.hand["l"]["along"]
    way = unit((m.p("index_01_l") + rot(m.g("hand_l"), across * .016 - along * .034 + np.cross(across, along) * .012))[0] - hold)          # it lies in the fold of the thumb
    nib = hold - way * ((hold[1] - y - .001) / way[1])
    hand = m.g("hand_l")[0]
    return rig.at("hand_l") + rot(inv(hand), nib - m.p("hand_l")[0]), rot(inv(hand), way)
