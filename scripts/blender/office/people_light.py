"""The light that reaches the people, measured in the room itself.

A small cube of paper stands where somebody can sit, stand or walk, at the height of the chest and at that of the face; Cycles
tells how much light falls on each of its six sides, by day (without the direct sun, which the scene draws itself with its
shadows) and in the evening. It prints what `frontend/src/pages/office/person.js` keeps as LIGHT: one byte a value, its square
times 4, in the order day then night, place, height, side (+x -x +y -y +z -z), red green blue; the light is divided by pi.

    blender -b --python scripts/blender/office/people_light.py -- <work folder of room.py> <file to write>
"""
import base64
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import room  # noqa: E402

HEIGHTS, TOP = (0.9, 1.4), 4.0
SIDES = np.array([(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)], float)


def places():
    plan = json.loads((Path(__file__).parent / "layout.json").read_text())
    out = []
    for who, seat in plan["seat"].items():
        a = math.radians(seat["turn"])
        for x, z in ((0, 0.06), plan["stand"][who][:2], plan["visit"][who][:2]):
            out.append((seat["at"][0] + x * math.cos(a) + z * math.sin(a), seat["at"][2] - x * math.sin(a) + z * math.cos(a)))
    out += [(s["at"][0], s["at"][2]) for name, s in plan["spots"].items() if name.startswith("stand.")]
    return out + [tuple(p) for p in plan["way"].values()]


def cubes(spots, r=0.012):
    points, faces = [], []
    for x, z in spots:
        for y in HEIGHTS:
            for n in SIDES:
                a = np.roll(n, 1)
                b = np.cross(n, a)
                faces.append([len(points) + k for k in range(4)])
                points += [np.array((x, y, z)) + r * (n + s * a + t * b) for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    mesh = bpy.data.meshes.new("cubes")
    mesh.from_pydata([p.tolist() for p in points], [], faces)
    mesh.color_attributes.new("light", "FLOAT_COLOR", "CORNER")
    paper = bpy.data.materials.new("paper")
    paper.use_nodes = True
    bsdf = paper.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value, bsdf.inputs["Specular IOR Level"].default_value = 1, 0
    mesh.materials.append(paper)
    ob = bpy.data.objects.new("cubes", mesh)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def bake(ob, passes):
    for o in bpy.context.scene.objects:
        o.select_set(o == ob)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.bake(type="DIFFUSE", pass_filter=passes, target="VERTEX_COLORS")
    a = np.empty(len(ob.data.loops) * 4, np.float32)
    ob.data.color_attributes["light"].data.foreach_get("color", a)
    return a.reshape(-1, 4, 4)[..., :3].mean(1)


def measured(work, mode, spots):
    room.WORK = work
    room.opened(work, mode)
    s = room.cycles(2048)
    s.cycles.use_adaptive_sampling = s.cycles.use_denoising = False
    s.cycles.sample_clamp_indirect = 8.0 if mode == "day" else 0.8
    bpy.data.objects["rest"].hide_render = True
    ob = cubes(spots)
    light = bake(ob, {"DIRECT", "INDIRECT"})
    if mode == "day":
        for o in bpy.context.scene.objects:
            if o.type == "LIGHT" and o.data.type != "SUN":
                o.hide_render = True
        bpy.context.scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0
        light = light - bake(ob, {"DIRECT"})
    light = np.clip(light, 0, TOP)
    print(mode, "median", np.median(light, 0), "max", light.max(0), flush=True)
    for (x, z), one in zip(spots, light.reshape(-1, len(HEIGHTS), 6, 3)):
        print(f"  {x:5.2f} {z:5.2f}", " | ".join(" ".join(f"{v:.2f}" for v in side.mean(1)) for side in one), " front", np.round(one[-1][4], 2), flush=True)
    return light


if __name__ == "__main__":
    work, out = (Path(a).resolve() for a in sys.argv[sys.argv.index("--") + 1:])
    spots = places()
    all_of_it = np.stack([measured(work, mode, spots) for mode in ("day", "night")])
    out.write_text(json.dumps({"at": [round(float(v), 2) for p in spots for v in p], "light": base64.b64encode(np.round(np.sqrt(all_of_it / TOP) * 255).astype(np.uint8).tobytes()).decode()}))
