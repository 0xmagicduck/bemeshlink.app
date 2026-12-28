"""The five people of the support office, as published: their files keep to the budget and to what the scene expects (nodes,
materials, faces, clips), and their gestures land where the furniture is. Written by scripts/blender/office/people.py."""
import array
import bisect
import json
import math
import re
import shutil
import struct
import subprocess
import unittest
import zlib

from tests.test_flash_page import ROOT, WEB

NODE = shutil.which("node")
PEOPLE = ("lotte", "bram", "ines", "victor", "nora")
LOOPS = {"sit", "type", "write", "read_sit", "walk", "walk_carry", "idle", "read_stand", "talk"}
ONCE = {"stand_up", "sit_down", "nod", "pick", "give", "wave", "receive"}
CALLS = {"call_up", "call", "call_down"}                       # Nora has no telephone
SEATED = ("sit", "type", "write", "read_sit")
LAYOUT = json.loads((ROOT / "scripts/blender/office/layout.json").read_text(encoding="utf-8"))
WORK = LAYOUT["work"]
NAMES = json.loads((WEB / "office.json").read_text(encoding="utf-8"))
KINDS = {5120: "b", 5121: "B", 5122: "h", 5123: "H", 5125: "I", 5126: "f"}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def turned(q, v):
    x, y, z, w = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def times(a, b):
    return (a[3] * b[0] + a[0] * b[3] + a[1] * b[2] - a[2] * b[1], a[3] * b[1] - a[0] * b[2] + a[1] * b[3] + a[2] * b[0],
            a[3] * b[2] + a[0] * b[1] - a[1] * b[0] + a[2] * b[3], a[3] * b[3] - a[0] * b[0] - a[1] * b[1] - a[2] * b[2])


class Person:
    """A GLB read with the standard library, and its skeleton posed by a clip."""

    def __init__(self, who):
        self.files = sorted((WEB / "vendor").glob(f"office-{who}-*"))
        blob = zlib.decompress((WEB / "vendor" / NAMES[who + ".bin"]).read_bytes())
        size = struct.unpack_from("<I", blob, 12)[0]
        self.doc, self.bin = json.loads(blob[20:20 + size]), blob[28 + size:]
        self.nodes = self.doc["nodes"]
        self.parent = {c: i for i, n in enumerate(self.nodes) for c in n.get("children", ())}
        self.index = {n["name"]: i for i, n in enumerate(self.nodes)}
        self.clips = {a["name"]: a for a in self.doc["animations"]}
        self.held = {}
        self.tracks = {}
        for name, a in self.clips.items():
            self.tracks[name] = {(self.nodes[c["target"]["node"]]["name"], c["target"]["path"]): [self.read(a["samplers"][c["sampler"]][k]) for k in ("input", "output")] for c in a["channels"]}

    def read(self, i):
        a = self.doc["accessors"][i]
        view, n = self.doc["bufferViews"][a["bufferView"]], WIDTH[a["type"]]
        flat = array.array(KINDS[a["componentType"]], self.bin[view["byteOffset"]:view["byteOffset"] + view["byteLength"]])
        step = view.get("byteStride", n * flat.itemsize) // flat.itemsize
        rows = [tuple(flat[k:k + n]) for k in range(0, len(flat), step)]
        return [tuple(max(v / 32767, -1) for v in r) for r in rows] if a.get("normalized") else rows

    def length(self, clip):
        return max(t[0][-1][0] for t in self.tracks[clip].values())

    def value(self, clip, bone, path, t, rest):
        track = self.tracks.get(clip, {}).get((bone, path))
        if not track:
            return rest
        at, out = [k[0] for k in track[0]], track[1]
        i = min(max(bisect.bisect_right(at, t) - 1, 0), max(len(at) - 2, 0))
        if len(at) == 1:
            return out[0]
        u = min(max((t - at[i]) / (at[i + 1] - at[i]), 0), 1)
        a, b = out[i], out[i + 1]
        if path == "rotation" and sum(x * y for x, y in zip(a, b)) < 0:
            b = tuple(-x for x in b)
        v = [x + (y - x) * u for x, y in zip(a, b)]
        if path == "rotation":
            size = math.sqrt(sum(x * x for x in v))
            v = [x / size for x in v]
        return tuple(v)

    def pose(self, clip, t, bone, point=(0, 0, 0)):
        """Where a point of a bone is in the person's own frame, and the bone's turn. No clip: as modelled, soles on the floor."""
        chain, i = [], self.index[bone]
        while i in self.parent:
            chain.append(self.nodes[i])
            i = self.parent[i]
        turn, place = (0, 0, 0, 1), (0, 0, 0)
        for n in reversed(chain):
            move = turned(turn, self.value(clip, n["name"], "translation", t, n.get("translation", (0, 0, 0))))
            place = tuple(a + b for a, b in zip(place, move))
            turn = times(turn, self.value(clip, n["name"], "rotation", t, tuple(n.get("rotation", (0, 0, 0, 1)))))
        return tuple(a + b for a, b in zip(place, turned(turn, point))), turn

    def skin(self, clip, t, side):
        """How high the lowest skin of a hand is."""
        if side not in self.held:
            q, rig = next(m["primitives"][0]["attributes"] for m in self.doc["meshes"] if m["name"] == "body"), self.doc["skins"][0]
            at, joints, weights, back = (self.read(k) for k in (q["POSITION"], q["JOINTS_0"], q["WEIGHTS_0"], rig["inverseBindMatrices"]))
            names = [self.nodes[i]["name"] for i in rig["joints"]]
            hand = {i for i, n in enumerate(names) if n.endswith("_" + side) and n.startswith(("hand", "index", "middle", "ring", "pinky", "thumb"))}
            self.held[side] = [[(w / sum(ws), names[j], [p[k] * back[j][0] + back[j][12 + k] for k in range(3)]) for j, w in zip(js, ws) if w]
                               for p, js, ws in zip(at, joints, weights) if all(j in hand for j, w in zip(js, ws) if w)]
        bones = {n: self.pose(clip, t, n) for n in {n for v in self.held[side] for _, n, _ in v}}
        return min(sum(w * (bones[n][0][1] + turned(bones[n][1], q)[1]) for w, n, q in v) for v in self.held[side])

    def sole(self, clip, t, side):
        """Heel, ball and toe of a shoe, where they touch the floor."""
        ankle, ball = self.pose(None, 0, "foot_" + side)[0][1], self.pose(None, 0, "ball_" + side)[0][1]
        return [self.pose(clip, t, bone + side, point)[0] for bone, point in (("foot_", (0, -ankle, -.045)), ("ball_", (0, -ball, 0)), ("ball_", (0, -ball, .055)))]


class TestOfficePeople(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.people = {who: Person(who) for who in PEOPLE}

    def test_weight(self):
        total = 0
        for who, p in self.people.items():
            with self.subTest(who):
                size = sum(f.stat().st_size for f in p.files)
                total += size
                self.assertLessEqual(size, 1024 * 1024)
                primitives = [m["primitives"][0] for m in p.doc["meshes"]]
                self.assertLessEqual(len(primitives), 6)
                hair = next(m["extras"]["strands"] for m in p.doc["meshes"] if m["name"] == "strands")         # lines, which the scene makes into ribbons
                self.assertEqual(sum(n * k for n, k in hair), p.doc["accessors"][next(m["primitives"][0]["attributes"]["POSITION"] for m in p.doc["meshes"] if m["name"] == "strands")]["count"])
                self.assertLessEqual(sum(p.doc["accessors"][q["indices"]]["count"] // 3 for q in primitives) + sum(n * (k - 1) * 2 for n, k in hair), 45000)
        self.assertLessEqual(total, 4.8 * 1024 * 1024)

    def test_what_the_scene_reads(self):
        for who, p in self.people.items():
            with self.subTest(who):
                self.assertEqual(p.doc["extensionsRequired"], ["KHR_mesh_quantization"])          # no decoder in WebAssembly
                self.assertNotIn("images", p.doc)
                names = [m["name"] for m in p.doc["materials"]]
                self.assertEqual(names[:4], ["body", "eyes", "hair", "clothes"])
                parts = {f.name[len(f"office-{who}-"):-len("-1.webp")] for f in p.files if f.suffix == ".webp"}
                self.assertEqual(parts, {"body", "body-n", "body-r", "eyes", "hair", "clothes", "clothes-n"})
                self.assertTrue(all(f.read_bytes()[8:12] == b"WEBP" for f in p.files if f.suffix == ".webp"))
                for mesh in (m for m in p.doc["meshes"] if m["name"] in ("body", "eyes", "hair", "strands")):
                    self.assertEqual(sorted({"brow", *mesh["extras"]["targetNames"]}), sorted(["blink", "smile", "brow", "frown", "jaw", "look_l", "look_r", "look_u", "look_d"]))         # a brow does not move the eyes
                self.assertEqual({p.nodes[p.parent[p.index[n]]]["name"] for n in ("hold", "hold_l", "pen")}, {"hand_r", "hand_l"})

    def test_clips(self):
        for who, p in self.people.items():
            with self.subTest(who):
                self.assertEqual(set(p.clips), LOOPS | ONCE | (CALLS if who != "nora" else set()))
                for name, clip in p.clips.items():
                    loops = name in LOOPS or name == "call"
                    self.assertEqual(clip["extras"]["loop"], loops, name)
                    for (bone, path), (at, out) in p.tracks[name].items():
                        if loops and path == "rotation" and len(out) > 1:
                            self.assertLess(min(math.dist(out[0], [k * v for v in out[-1]]) for k in (1, -1)), .001, (name, bone))
                for a, b in (("idle", "nod"), ("idle", "pick"), ("sit", "stand_up"), ("idle", "sit_down"), ("idle", "wave"), ("sit", "receive"), ("sit", "call_up")):          # they start where the loop before them does
                    for bone in ("head", "hand_l", "hand_r", "ball_l", "ball_r") if b in p.clips else ():
                        self.assertLess(math.dist(p.pose(a, 0, bone)[0], p.pose(b, 0, bone)[0]), .012, (b, bone))
                for name in ("pick", "give"):
                    self.assertTrue(0 < p.clips[name]["extras"]["contact"] < p.length(name))
                for name in ("stand_up", "sit_down"):
                    self.assertTrue(0 < p.clips[name]["extras"]["clear"] < p.length(name))

    def test_seated_at_the_desk(self):
        for who, p in self.people.items():
            with self.subTest(who):
                for name in SEATED:
                    for k in range(9):
                        t = p.length(name) * k / 8
                        hip = p.pose(name, t, "pelvis")[0]
                        self.assertTrue(abs(hip[0]) < .03 and abs(hip[2]) < .12 and .07 < hip[1] - WORK["seat"] < .17, (name, hip))
                        for s in "lr":
                            self.assertAlmostEqual(min(q[1] for q in p.sole(name, t, s)), 0, delta=.004, msg=name)
                            for finger in ("index", "middle", "ring"):
                                self.assertGreater(p.pose(name, t, f"{finger}_03_{s}")[0][1], WORK["desk"] - .005, (name, finger))        # nothing through the desk
                keys = WORK["keys"]
                for k in range(9):
                    for s, side in (("l", 1), ("r", -1)):
                        x, y, z = p.pose("type", p.length("type") * k / 8, "middle_03_" + s)[0]
                        self.assertTrue(.01 < x * side < .16 and abs(y - keys[1]) < .05 and abs(z - keys[2]) < .07, (x, y, z))
                    pen = p.pose("write", p.length("write") * k / 8, "pen")[0]
                    self.assertLess(math.dist(pen, WORK["letter"]), .11)

    def test_the_hands_lie_on_the_desk(self):
        for who, p in self.people.items():
            for name in ("sit", "read_sit"):
                with self.subTest(who, clip=name):
                    for k in range(5):
                        low = sorted(p.skin(name, p.length(name) * k / 4, s) - WORK["desk"] for s in "lr")
                        self.assertTrue(-.004 < low[0] < .004, low)
                        self.assertLess(low[1], .035)                       # the other one too, or on the first

    def test_a_letter_goes_from_hand_to_hand(self):
        for who, p in self.people.items():
            about, (x, z, turn, _) = p.clips["receive"]["extras"], LAYOUT["visit"][who]
            self.assertTrue(0 < about["contact"] < about["down"] < p.length("receive"))
            taken, laid = (p.pose("receive", about[k], about["hold"])[0] for k in ("contact", "down"))
            self.assertLess(math.dist(laid, WORK["letter"]), .04, who)
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            for giver, q in self.people.items():
                with self.subTest(who, giver=giver):
                    a, y, b = q.pose("give", q.clips["give"]["extras"]["contact"], "hold")[0]
                    self.assertLess(math.dist(taken, (x + a * c + b * s, y, z - a * s + b * c)), .03)

    def test_the_handset_goes_from_the_desk_to_the_ear(self):
        room = (ROOT / "frontend/src/pages/office/room.js").read_text(encoding="utf-8")            # where the scene puts the telephone, and the handset on it
        x, z, turn = map(float, re.search(r"PHONE = \{ x: ([-\d.]+), z: ([-\d.]+), turn: ([-\d.]+) \}", room).groups())
        a, y, b = map(float, re.search(r"lies\.position\.set\(([-\d.]+), ([-\d.]+), ([-\d.]+)\)", room).groups())
        lies = (x + a * math.cos(turn) + b * math.sin(turn), WORK["letter"][1] - .004 + y + .022, z - a * math.sin(turn) + b * math.cos(turn))
        for who, p in self.people.items():
            if who == "nora":
                continue
            with self.subTest(who):
                for name in ("call_up", "call_down"):
                    self.assertLess(math.dist(p.pose(name, p.clips[name]["extras"]["contact"], "hold")[0], lies), .03, name)
                at = []
                for k in range(9):
                    (head, turn_), (held, _) = (p.pose("call", p.length("call") * k / 8, bone) for bone in ("head", "hold"))
                    at.append(turned(tuple(-v for v in turn_[:3]) + turn_[3:], [i - j for i, j in zip(held, head)]))
                self.assertLess(max(math.dist(q, at[0]) for q in at), .008)              # it follows the head
                self.assertTrue(-.13 < at[0][0] < -.07 and -.03 < at[0][1] < .10 and 0 < at[0][2] < .10, at[0])
                for k in range(9):                              # an elbow well above the shoulder tears the sleeve and the waistcoat
                    elbow, shoulder = (p.pose("call", p.length("call") * k / 8, bone)[0] for bone in ("lowerarm_r", "upperarm_r"))
                    self.assertLess(elbow[1] - shoulder[1], .05)

    @unittest.skipUnless(NODE, "Node.js is not installed")
    def test_what_a_clip_does_not_know(self):
        run = subprocess.run([NODE, str(ROOT / "tests/js/office_person.mjs"), str(ROOT / "frontend/src/pages/office/person.js"), str(WEB / "vendor")], cwd=ROOT, capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        if "three.js is not installed" in run.stdout:
            self.skipTest("three.js is not installed")

    def test_the_feet_stand_on_the_floor(self):
        for who, p in self.people.items():
            with self.subTest(who):
                for name in ("idle", "talk", "read_stand", "nod", "wave"):
                    for k in range(9):
                        for s in "lr":
                            self.assertAlmostEqual(min(q[1] for q in p.sole(name, p.length(name) * k / 8, s)), 0, delta=.004, msg=name)

    def test_the_letter_is_taken_and_laid(self):
        for who, p in self.people.items():
            with self.subTest(who):
                for name in ("pick", "give"):
                    x, y, z = p.pose(name, p.clips[name]["extras"]["contact"], "hold")[0]
                    self.assertTrue(abs(x) < .12 and 1.0 < y < 1.25 and .45 < z < .68, (name, x, y, z))

    def test_the_foot_on_the_floor_goes_back_at_the_speed_of_the_walk(self):
        for who, p in self.people.items():
            with self.subTest(who):
                for name in ("walk", "walk_carry"):
                    speed, long, n = p.clips[name]["extras"]["speed"], p.length(name), 64
                    self.assertTrue(.8 < speed < 1.6, speed)
                    slip, count = 0, 0
                    for s in "lr":
                        at = [p.sole(name, long * k / n, s) for k in range(n + 1)]
                        self.assertGreater(min(q[1] for spots in at for q in spots), -.006, name)
                        for a, b in zip(at, at[1:]):
                            k = min(range(3), key=lambda k: a[k][1])
                            if max(a[k][1], b[k][1]) < .005:
                                slip += abs((a[k][2] - b[k][2]) / (long / n) - speed)
                                count += 1
                    self.assertGreater(count, n * .8, name)          # one foot or the other on the floor most of the time
                    self.assertLess(slip / count, .12 * speed, name)


if __name__ == "__main__":
    unittest.main()
