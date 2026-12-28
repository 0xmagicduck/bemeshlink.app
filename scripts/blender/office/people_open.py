"""How much of the light around reaches each point of a person: under the chin, between the fingers, in a collar, in the depth
of the hair. Cycles measures it under a sky a little brighter above than below, everything that is worn in its place."""
import bpy
import numpy as np

import people_body as body

ABOVE, BELOW = 1.0, .45


def sky():
    w = bpy.data.worlds.new("open")
    w.use_nodes = True
    n, links = w.node_tree.nodes, w.node_tree.links
    co, sep, to = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeSeparateXYZ"), n.new("ShaderNodeMapRange")
    for k, v in (("From Min", -1), ("From Max", 1), ("To Min", BELOW), ("To Max", ABOVE)):
        to.inputs[k].default_value = v
    links.new(co.outputs["Generated"], sep.inputs[0])
    links.new(sep.outputs[1], to.inputs[0])                     # our y is up
    links.new(to.outputs[0], n["Background"].inputs["Strength"])
    n["Background"].inputs["Color"].default_value = (1, 1, 1, 1)
    return w


def paper(through):
    m = bpy.data.materials.new("paper")
    m.use_nodes = True
    n = m.node_tree.nodes
    bsdf = n["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value, bsdf.inputs["Specular IOR Level"].default_value = 1, 0
    bsdf.inputs["Alpha"].default_value = 1 - through
    return m


def free(n):
    """What a point that nothing hides would get."""
    return (ABOVE + BELOW) / 2 + (ABOVE - BELOW) / 3 * n[..., 1]


def openness(things, samples=96):
    """things: name -> dict(part, through = the share of light it lets pass, size = half that of the picture over 'at', or None for the
    vertices, or 0 for what only gives shade). Returns name -> 0 to 1."""
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)
    s = bpy.context.scene
    s.world, s.render.engine = sky(), "CYCLES"
    s.cycles.device, s.cycles.samples, s.cycles.use_adaptive_sampling, s.cycles.use_denoising = "CPU", samples, False, False
    s.cycles.transparent_max_bounces, s.render.threads_mode, s.render.threads = 24, "FIXED", 8
    s.render.bake.margin = 6
    made, out = {}, {}
    for name, t in things.items():
        q = t["part"]
        me = bpy.data.meshes.new(name)
        me.from_pydata(q["pos"].tolist(), [], q["tri"].tolist())
        me.shade_smooth()
        me.uv_layers.new(name="at").data.foreach_set("uv", (q["at"] if t.get("size") else np.zeros((len(q["tri"]), 3, 2))).astype(np.float32).ravel())
        me.color_attributes.new("light", "FLOAT_COLOR", "CORNER")
        me.materials.append(paper(t.get("through", 0)))
        made[name] = bpy.data.objects.new(name, me)
        s.collection.objects.link(made[name])
    for name, t in things.items():
        size, ob, q = t.get("size", 0), made[name], t["part"]
        if size == 0:
            continue
        for o in s.objects:
            o.select_set(o == ob)
        bpy.context.view_layer.objects.active = ob
        if size:
            im = bpy.data.images.new("open", size, size, alpha=True, float_buffer=True)
            im.colorspace_settings.name = "Non-Color"
            nodes = ob.data.materials[0].node_tree.nodes
            node = nodes.new("ShaderNodeTexImage")
            node.image, nodes.active = im, node
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT"}, use_clear=True)
            a = np.empty(size * size * 4, np.float32)
            im.pixels.foreach_get(a)
            out[name] = a.reshape(size, size, 4)[..., 0].repeat(2, 0).repeat(2, 1)
        else:
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT"}, target="VERTEX_COLORS")
            a = np.empty(len(q["tri"]) * 12, np.float32)
            ob.data.color_attributes["light"].data.foreach_get("color", a)
            total, count = np.zeros(len(q["pos"])), np.zeros(len(q["pos"]))
            np.add.at(total, q["tri"].ravel(), a.reshape(-1, 4)[:, 0])
            np.add.at(count, q["tri"].ravel(), 1)
            out[name] = np.clip(total / np.maximum(count, 1) / free(body.normals(q["pos"], q["tri"])), 0, 1)
    return out
