"""The room of the support office (page /support): modelled and lit here, drawn live by frontend/src/pages/office.js.

    python3 room.py fetch <work>                                        # the scans: Poly Haven and ambientCG, CC0 (CREDITS.md)
    python3 room.py print <work>                                        # what is printed or painted: one picture for all small things
    blender -b --factory-startup --python room.py -- build <work>       # the room from layout.json, unwrapped -> room.blend
    blender ... -- look <work> day|night <camera> [WxH] [samples]       # a still, to judge it
    blender ... -- view|bake|env <work> day|night [size] [samples]      # the roofs outside, the light on the walls, the light in the air
    blender ... -- mesh <work>                                          # vertices and anchors -> office-room-1.bin
    python3 room.py ship <work>                                         # -> meshinsight/web/vendor/office-*
    python3 room.py check                                               # what was shipped: anchors, walks, weight

Points are written as in the file that is shipped: metres, x to the right, y up, z towards the visitor. Blender's own z axis
is never used: the meshes keep these axes and the camera, the sky and the sun are turned instead."""
from __future__ import annotations

import json
import math
import random
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
VENDOR = ROOT / "meshinsight/web/vendor"
LAYOUT = json.loads((HERE / "layout.json").read_text(encoding="utf-8"))
AGENTS = ("lotte", "bram", "ines", "victor", "nora")

MODELS = ("vintage_radio_transceiver retro_multimeter clipboard cardboard_box_01 potted_plant_02 pachira_aquatica_01 "
          "calathea_orbifolia_01 book_encyclopedia_set_01 throw_pillows_01 jug_01 "
          "vintage_stapler magnifying_glass_01").split()
TEXTURES = "oak_veneer_01 poly_wool_herringbone clay_roof_tiles_03 clay_roof_tiles_02 roof_slates_02 red_brick_03 brick_wall_10 painted_plaster_wall".split()
GROUND = "WoodFloor053 Bricks060".split()                      # ambientCG
SKIES = {"day": "kloofendal_48d_partly_cloudy_puresky", "night": "qwantani_dusk_2_puresky"}


# ---------------------------------------------------------------- the scans
def get(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "asset-client"}), timeout=300) as answer:
        return answer.read()


def fetch(work: Path) -> None:
    def save(path: Path, url: str) -> None:
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(get(url))
    for name in MODELS:
        file = json.loads(get(f"https://api.polyhaven.com/files/{name}"))["gltf"]["1k"]["gltf"]
        for path, part in {f"{name}_1k.gltf": file, **file["include"]}.items():
            save(work / "raw/m" / name / path, part["url"])
    for name in TEXTURES:
        files = json.loads(get(f"https://api.polyhaven.com/files/{name}"))
        for part, short in (("Diffuse", "diff"), ("nor_gl", "nor"), ("Rough", "rough")):
            save(work / "raw/t" / name / f"{short}.jpg", files[part]["2k"]["jpg"]["url"])
    for name in GROUND:
        archive = work / "raw/a" / f"{name}.zip"
        save(archive, f"https://ambientcg.com/get?file={name}_2K-JPG.zip")
        with zipfile.ZipFile(archive) as z:
            for part in ("Color", "NormalGL", "Roughness", "AmbientOcclusion"):
                z.extract(f"{name}_2K-JPG_{part}.jpg", work / "raw/a" / name)
    for name in SKIES.values():
        save(work / "raw/h" / f"{name}.exr", json.loads(get(f"https://api.polyhaven.com/files/{name}"))["hdri"]["4k"]["exr"]["url"])


# ---------------------------------------------------------------- printed things: one atlas for everything that is not brick, floor, wood or cloth
SHEET = 2048
#  paints: colour, roughness, metal
PAINT = {
    "plaster": ("#ece8e0", 0.92, 0), "white": ("#e6e3dc", 0.5, 0), "ceramic": ("#eeebe4", 0.16, 0), "paper": ("#e9e4d8", 0.9, 0),
    "steel": ("#23262a", 0.42, 0), "black": ("#17181a", 0.5, 0), "rubber": ("#1a1a1b", 0.85, 0), "gloss": ("#0b0c0d", 0.12, 0), "zinc": ("#b9bcbd", 0.36, 1),
    "chrome": ("#d6d8d9", 0.14, 1), "brass": ("#b48f58", 0.3, 1), "grey": ("#7d8183", 0.5, 0), "pale": ("#c3c6c5", 0.45, 0), "dark": ("#43474b", 0.55, 0),
    "mail": ("#9c2a22", 0.28, 0), "mail2": ("#772019", 0.4, 0), "green": ("#2f4a3d", 0.3, 0), "sage": ("#8b9a86", 0.55, 0), "teal": ("#2c5f63", 0.4, 0),
    "navy": ("#26364a", 0.55, 0), "blue": ("#4d7391", 0.5, 0), "sky": ("#9db7c4", 0.55, 0), "wine": ("#5d2530", 0.6, 0), "pink": ("#cf9d97", 0.6, 0),
    "terracotta": ("#a55c3d", 0.8, 0), "rust": ("#94492c", 0.55, 0), "tan": ("#9a6b45", 0.5, 0), "kraft": ("#a98560", 0.92, 0), "cork": ("#9c7350", 0.95, 0),
    "soil": ("#2e241c", 1, 0), "leather": ("#4a2c1e", 0.42, 0), "olive": ("#5b5d3e", 0.6, 0), "led": ("#6fd08a", 0.3, 0),
    "stem": ("#5c7a41", 0.6, 0), "rose": ("#b9505c", 0.65, 0), "lilac": ("#8a7aa8", 0.65, 0), "door": ("#3b5158", 0.38, 0),
    "copper": ("#b4714f", 0.35, 1), "ink": ("#20252c", 0.8, 0), "bulb": ("#fff3df", 0.4, 0),
}
#  scans that share the atlas: folder, picture, size of the cell
SCANS = {
    "radio": ("vintage_radio_transceiver", "vintage_radio_transceiver", 320), "radio2": ("vintage_radio_transceiver", "vintage_radio_transceiver_accessories", 256),
    "meter": ("retro_multimeter", "retro_multimeter", 160), "clipboard": ("clipboard", "clipboard", 128),
    "box": ("cardboard_box_01", "cardboard_box_01", 256), "pot": ("potted_plant_02", "potted_plant_02_pot", 160), "bark": ("pachira_aquatica_01", "pachira_aquatica_01_bark", 128),
    "pachira": ("pachira_aquatica_01", "pachira_aquatica_01_leaves", 256), "calathea": ("calathea_orbifolia_01", "calathea_orbifolia_01", 256),
    "lawbooks": ("book_encyclopedia_set_01", "book_encyclopedia_set_01_cover", 256),
    "pillow": ("throw_pillows_01", "throw_pillows_01", 160), "jug": ("jug_01", "jug_01", 160),
    "stapler": ("vintage_stapler", "vintage_stapler", 128), "glass": ("magnifying_glass_01", "magnifying_glass_01", 64),
}
PRINTS = {
    "map": (672, 576), "text1": (184, 260), "text2": (184, 260), "text3": (184, 260), "proof1": (184, 260), "proof2": (184, 260), "hand": (184, 260), "form": (184, 260),
    "envelope": (240, 160), "envelope2": (240, 160), "sketch1": (240, 170), "sketch2": (240, 170), "keys": (420, 140), "keys2": (300, 110), "lid": (360, 240), "scope": (280, 180),
    "rack": (420, 96), "spines": (840, 170), "binders": (420, 190), "clock": (256, 256), "poster1": (200, 280), "poster2": (200, 280), "poster3": (240, 180), "notes": (240, 180),
    "calendar": (170, 200), "phone": (90, 180), "tablet": (240, 170), "rug": (420, 280), "switch": (64, 64), "book1": (150, 200), "book2": (150, 200),
    "book3": (150, 200), "slot": (200, 110), "chart": (200, 260), "photo1": (120, 90), "photo2": (120, 90), "photo3": (90, 120), "vent": (128, 64), "tag": (100, 60),
}


def cells() -> dict[str, tuple[int, int, int, int]]:
    """Where each paint, print and scan lies in the atlas: shelves, tallest first."""
    sizes = {**{f"@{k}": (48, 48) for k in PAINT}, **{k: (s, s) for k, (_, _, s) in SCANS.items()}, **PRINTS}
    out, x, y, row = {}, 0, 0, 0
    for name, (w, h) in sorted(sizes.items(), key=lambda s: (-s[1][1], -s[1][0], s[0])):
        if x + w + 8 > SHEET:
            x, y, row = 0, y + row, 0
        out[name] = (x + 4, y + 4, w, h)
        x, row = x + w + 8, max(row, h + 8)
    assert y + row <= SHEET, f"the atlas is full: {y + row}"
    return out


CELLS = cells()


def drawn() -> tuple[str, str]:
    """The atlas and its roughness (green) and metal (blue), as SVG. Letters are bars: nothing here can be read."""
    r = random.Random(42)
    ink, colour, rough = "#2b2e33", [], []

    def rect(x, y, w, h, fill, rx=0.0, turn=0.0, op=1.0, extra=""):
        t = f' transform="rotate({turn:.1f} {x + w / 2:.1f} {y + h / 2:.1f})"' if turn else ""
        return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{rx}" fill="{fill}" opacity="{op}"{t} {extra}/>'

    def circle(x, y, q, fill, extra=""):
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{q:.1f}" fill="{fill}" {extra}/>'

    def line(points, stroke, w=1.0, extra=""):
        return f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in points)}" fill="none" stroke="{stroke}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round" {extra}/>'

    def words(x, y, w, fill=ink, h=2.2, op=0.75):
        out, at = [], x
        while at < x + w - 4:
            n = min(r.uniform(5, 19), x + w - at)
            out.append(rect(at, y, n, h, fill, 0.8, 0, op))
            at += n + 3
        return "".join(out)

    def page(w, h, rows, left=18, top=22, gap=8.2, head=True, fill=ink):
        out = [rect(0, 0, w, h, "#efebe1")]
        y = top
        if head:
            out.append(rect(left, y, w * 0.45, 5, fill, 1, 0, 0.85))
            y += 18
        for i in range(rows):
            if y > h - 18:
                break
            if r.random() < 0.13:
                y += gap * 0.8
                continue
            out.append(words(left, y, (w - 2 * left) * (r.uniform(0.35, 0.8) if r.random() < 0.18 else 1), fill))
            y += gap
        return "".join(out)

    def script(x, y, w, stroke="#27405f", rows=1, gap=16, wide=1.3):
        out = []
        for k in range(rows):
            at, pts = x, []
            end = x + w * (r.uniform(0.4, 0.8) if k == rows - 1 else 1)
            while at < end:
                pts.append((at, y + k * gap + r.uniform(-4.5, 4.0)))
                at += r.uniform(1.8, 3.6)
                if r.random() < 0.13:
                    out.append(line(pts, stroke, wide))
                    pts, at = [], at + 6
            if len(pts) > 1:
                out.append(line(pts, stroke, wide))
        return "".join(out)

    def draw(name, w, h):
        red = "#b3282a"
        if name.startswith("text"):
            return page(w, h, 40)
        if name.startswith("proof"):
            s = page(w, h, 40, gap=11)
            for _ in range(7):
                x, y = r.uniform(20, w - 60), r.uniform(40, h - 30)
                s += r.choice([line([(x, y), (x + r.uniform(20, 46), y + r.uniform(-1, 1))], red, 2), f'<ellipse cx="{x + 14:.0f}" cy="{y:.0f}" rx="18" ry="7" fill="none" stroke="{red}" stroke-width="1.8"/>'])
                s += script(w - 17, y, 14, red, 1, 10, 1.6)
            return s
        if name == "hand":
            return rect(0, 0, w, h, "#ece4d2") + script(18, 26, w - 36, rows=13)
        if name == "form":
            return page(w, h, 5) + "".join(rect(18, 78 + 21 * k, w - 36, 14, "none", 1, 0, 0.6, f'stroke="{ink}" stroke-width="1"') + (words(24, 84 + 21 * k, r.uniform(30, 90), "#27405f")) for k in range(7)) + script(100, 240, 60)
        if name.startswith("envelope"):
            c = "#e4dac6" if name == "envelope" else "#d3dbe0"
            s = rect(0, 0, w, h, c) + rect(w - 46, 12, 32, 38, "#f2efe7") + rect(w - 43, 15, 26, 32, "#4d7391" if name == "envelope" else "#a3201b")
            s += "".join(line([(w - 120 + 5 * k, 26 + 4 * math.sin(k * 0.9 + j)) for k in range(18)][:16], ink, 1.1, 'opacity="0.6"') for j in range(3))
            return s + script(70, 78, 110, ink, 3, 18, 1.6) + words(14, 16, 50)
        if name.startswith("sketch"):
            s = rect(0, 0, w, h, "#f3f0e8") + "".join(circle(12 + 12 * i, 10 + 12 * j, 0.7, "#b9bcb8") for i in range(19) for j in range(14))
            for k in range(3):
                x = 18 + 74 * k + r.uniform(-4, 4)
                s += rect(x, 24, 52, 98, "none", 7, r.uniform(-2, 2), 1, f'stroke="{ink}" stroke-width="1.6"')
                s += "".join(rect(x + 6, 34 + 17 * j, 40 if j % 2 else 28, 9, r.choice(["#4d7391", "#c3c6c5", "#8b9a86", "#cf9d97"]), 2, r.uniform(-2, 2), 0.8) for j in range(5))
            return s + script(20, 146, 190, ink, 1) + line([(66, 70), (86, 60), (94, 70)], red, 1.8)
        if name.startswith("keys"):
            dark = name == "keys"
            s = rect(0, 0, w, h, "#1d1f21" if dark else "#c9ccca")
            rows, cols = 6, 19 if dark else 15
            kw, kh = (w - 12) / cols, (h - 10) / rows
            for j in range(rows):
                i = 0
                while i < cols:
                    n = 6 if j == 5 and i == 4 else 2 if (j, i) in ((2, 13), (3, 12), (4, 12)) else 1
                    n = min(n, cols - i)
                    if not (dark and i == 15 and n == 1):
                        x, y = 6 + i * kw, 5 + j * kh
                        s += rect(x + 0.6, y + 0.8, n * kw - 1.4, kh - 1.6, "#0f1011" if dark else "#a9adac", 2.5) + rect(x + 1.6, y + 1.2, n * kw - 3.4, kh - 4.2, "#34373a" if dark else "#eceeec", 2.2)
                        s += rect(x + 4.5, y + 4.2, 3.2, 3.6, "#c3c6c5" if dark else "#5b6062", 0.6, 0, 0.8)
                    i += n
            return s
        if name == "lid":
            s = rect(0, 0, w, h, "#9ea2a4")
            for x, y, q, a, b in ((62, 58, 26, "#2c5f63", "#e6e3dc"), (228, 132, 30, "#a3201b", "#e6e3dc"), (120, 146, 22, "#26364a", "#9db7c4"), (240, 52, 20, "#e6e3dc", "#2f4a3d")):
                s += circle(x, y, q, b) + circle(x, y, q - 3, a) + r.choice([line([(x - 11, y + 7), (x - 4, y - 8), (x + 3, y + 7), (x + 11, y - 6)], b, 3), circle(x, y, 7, b)])
            s += rect(140, 34, 58, 26, "#5d2530", 5, -9) + rect(148, 44, 42, 5, "#e6e3dc", 2, -9) + rect(28, 118, 46, 40, "#94492c", 6, 12) + circle(51, 138, 10, "#e6e3dc")
            return s + rect(168, 88, 40, 30, "#8b9a86", 15, 4) + circle(150, 100, 7, "#c3c6c5")
        if name == "scope":
            s = rect(0, 0, w, h, "#c9c7bd") + rect(12, 14, 142, 118, "#1c2321", 8) + "".join(line([(22 + 15.2 * i, 22), (22 + 15.2 * i, 124)], "#3d5a4c", 0.8) for i in range(9)) + "".join(line([(22, 22 + 17 * j), (144, 22 + 17 * j)], "#3d5a4c", 0.8) for j in range(7))
            s += line([(22 + k, 73 + 34 * math.sin(k * 0.05 + (k / 122) ** 2 * 14)) for k in range(0, 122, 2)], "#8ff0b4", 2.4)
            for i in range(3):
                for j in range(3):
                    s += circle(178 + 36 * i, 34 + 38 * j, 13 - 3 * (j == 2), "#3a3d40") + circle(178 + 36 * i, 34 + 38 * j, 9 - 3 * (j == 2), "#5c6063") + line([(178 + 36 * i, 34 + 38 * j), (178 + 36 * i + 7 * math.cos(i + j), 34 + 38 * j + 7 * math.sin(i + j))], "#e6e3dc", 2) + words(168 + 36 * i, 53 + 38 * j, 20, ink, 1.8)
            return s + "".join(circle(30 + 40 * i, 156, 8, "#a9abaa") + circle(30 + 40 * i, 156, 4, "#2b2e33") for i in range(6))
        if name == "rack":
            s = rect(0, 0, w, h, "#2a2d30") + rect(14, 14, 110, 44, "#16302e", 3) + line([(20 + 2 * k, 50 - 26 * math.exp(-((k - 24) / 3) ** 2) - 12 * math.exp(-((k - 38) / 5) ** 2) - r.uniform(0, 5)) for k in range(50)], "#8ff0d0", 1.4)
            s += "".join(circle(152 + 34 * i, 36, 12, "#111") + circle(152 + 34 * i, 36, 9, "#4a4e52") for i in range(4)) + "".join(rect(300 + 17 * i, 18 + 24 * j, 12, 14, "#4a4e52", 2) for i in range(6) for j in range(2))
            return s + "".join(circle(20 + 11 * i, 76, 2.6, ["#6fd08a", "#6fd08a", "#c9742c", "#3a3d40"][i % 4]) for i in range(12)) + words(160, 72, 220, "#9ea2a4")
        if name in ("spines", "binders"):
            s, x = "", 0.0
            hues = ["#5d2530", "#26364a", "#2f4a3d", "#d9d0bf", "#94492c", "#7d8183", "#17181a", "#9db7c4", "#e6e3dc", "#8b9a86", "#4d7391", "#a55c3d", "#43474b", "#cf9d97", "#2c5f63", "#a3201b"]
            n = 30 if name == "spines" else 7
            for k in range(n):
                c = hues[(k * 7 + k // 5) % len(hues)] if name == "spines" else ["#43474b", "#26364a", "#e6e3dc", "#43474b", "#5d2530", "#7d8183", "#2f4a3d"][k]
                p = "#2b2e33" if c in ("#d9d0bf", "#9db7c4", "#e6e3dc", "#8b9a86", "#cf9d97") else "#e6dcc4"
                q = w / n
                s += rect(x, 0, q, h, c) + rect(x, 0, 2, h, "#000", 0, 0, 0.18) + rect(x + q - 2, 0, 2, h, "#fff", 0, 0, 0.08)
                if name == "spines":
                    kind = k % 4
                    if kind == 0:
                        s += rect(x + q / 2 - 3, 26, 5, 84, p, 1, 0, 0.8) + rect(x + q / 2 - 3, 140, 5, 14, p, 1, 0, 0.8)
                    elif kind == 1:
                        s += rect(x + 3, 18, q - 6, 3, p, 0, 0, 0.8) + rect(x + 3, 24, q - 6, 1.5, p, 0, 0, 0.8) + rect(x + q / 2 - 2, 40, 4, 60, p, 1, 0, 0.7) + rect(x + 3, h - 22, q - 6, 3, p, 0, 0, 0.8)
                    elif kind == 2:
                        s += rect(x + 5, 30, q - 10, 46, p, 1, 0, 0.75) + rect(x + q / 2 - 1.5, 36, 3, 34, c, 0)
                    else:
                        s += rect(x + q / 2 - 4, 60, 3, 70, p, 0, 0, 0.7) + rect(x + q / 2 + 2, 60, 2, 46, p, 0, 0, 0.5) + circle(x + q / 2, 24, 5, p)
                else:
                    s += rect(x + 10, 18, q - 20, 62, "#efebe1", 2) + "".join(rect(x + 16, 28 + 12 * j, q - 34, 3, ink, 0, 0, 0.7) for j in range(4)) + circle(x + q / 2, h - 34, 10, "#b9bcbd") + circle(x + q / 2, h - 34, 7, "#111")
                x += q
            return s
        if name == "clock":
            s = rect(0, 0, w, h, "#f0ede5")
            for k in range(60):
                a, n = math.radians(6 * k), k % 5 == 0
                x, y = math.sin(a), -math.cos(a)
                s += line([(128 + 116 * x, 128 + 116 * y), (128 + (88 if n else 106) * x, 128 + (88 if n else 106) * y)], "#1b1d20", 7 if n else 2.2, 'style="stroke-linecap:butt"')
            return s
        if name == "poster1":
            return rect(0, 0, w, h, "#e6dfd0") + circle(118, 96, 56, "#a55c3d") + rect(0, 150, w, 130, "#26364a") + f'<path d="M0 190 Q60 140 110 185 T{w} 170 V{h} H0Z" fill="#8b9a86"/><path d="M0 232 Q80 196 130 232 T{w} 220 V{h} H0Z" fill="#2f4a3d"/>'
        if name == "poster2":
            s = rect(0, 0, w, h, "#1f3440")
            s += line([(100, 236), (100, 92)], "#e6e3dc", 4) + line([(76, 236), (100, 128), (124, 236)], "#e6e3dc", 2.4) + "".join(line([(100 - 24 * k / 5, 236 - 108 * (5 - k) / 5), (100 + 24 * (k + 1) / 5, 236 - 108 * (4 - k) / 5)], "#e6e3dc", 1.4) for k in range(5))
            s += "".join(f'<path d="M{100 - 20 * k} {92 - 6 * k} A{22 * k} {22 * k} 0 0 1 {100 + 20 * k} {92 - 6 * k}" fill="none" stroke="#cf9d97" stroke-width="3" opacity="{1 - 0.15 * k}"/>' for k in (1, 2, 3, 4))
            return s + words(60, 254, 84, "#e6e3dc", 4, 0.9)
        if name == "poster3":
            return rect(0, 0, w, h, "#ddd6c8") + "".join(f'<path d="M{20 + 8 * k} 180 Q{60 + 10 * k} {20 + 14 * k} {220 - 6 * k} {40 + 13 * k}" fill="none" stroke="{["#26364a", "#94492c", "#8b9a86"][k % 3]}" stroke-width="5"/>' for k in range(8))
        if name == "notes":
            s = ""
            for i in range(4):
                for j in range(3):
                    x, y = 60 * i, 60 * j
                    s += rect(x, y, 60, 60, ["#d9a9a2", "#a9c3cf", "#b3c4a6", "#e9e4d8"][(i + 2 * j) % 4]) + script(x + 8, y + 16, 44, ink, 3, 13, 1.4)
            return s
        if name == "calendar":
            s = rect(0, 0, w, h, "#efebe1") + rect(0, 0, w, 60, "#4d7391") + f'<path d="M0 60 L50 20 L84 48 L120 12 L{w} 60Z" fill="#26364a"/>'
            return s + "".join(rect(14 + 21 * i, 78 + 22 * j, 13, 9, "#a3201b" if i == 6 else ink, 1, 0, 0.55) for i in range(7) for j in range(5) if (j, i) not in ((0, 0), (0, 1), (4, 5), (4, 6)))
        if name in ("phone", "tablet"):
            s = rect(0, 0, w, h, "#10161b") + rect(4, 4, w - 8, h - 8, "#22313b")
            if name == "phone":
                return s + "".join(rect(12, 24 + 26 * k, [50, 62, 40, 58, 44][k], 17, ["#4d7391", "#5b6a72"][k % 2], 6) for k in range(5)) + rect(12, 156, 66, 12, "#3a4b56", 6)
            return s + rect(12, 14, 130, h - 28, "#35505c", 4) + line([(24, 120), (50, 90), (70, 104), (98, 60), (130, 44)], "#9fd3c0", 3) + "".join(rect(152, 18 + 24 * k, 72, 16, "#41545f", 4) for k in range(6))
        if name == "rug":
            s = rect(0, 0, w, h, "#d8cfbf")
            for i in range(-1, 7):
                for j in range(-1, 5):
                    x, y = 70 * i + (35 if j % 2 else 0), 70 * j
                    s += line([(x, y), (x + 35, y + 35), (x, y + 70), (x - 35, y + 35), (x, y)], "#3a3a3c", 4, 'opacity="0.85"') + (circle(x, y + 35, 4, "#94492c") if (i + j) % 2 else "")
            return s + rect(5, 5, w - 10, h - 10, "none", 0, 0, 0.9, 'stroke="#3a3a3c" stroke-width="6"')
        if name == "switch":
            return rect(0, 0, w, h, "#e9e6de") + rect(8, 8, 48, 48, "#f2f0ea", 4, 0, 1, 'stroke="#bdbab2" stroke-width="1.5"') + line([(32, 9), (32, 55)], "#bdbab2", 1.5)
        if name.startswith("book"):
            c, d = {"book1": ("#26364a", "#d9d0bf"), "book2": ("#5d2530", "#d8c59a"), "book3": ("#8b9a86", "#23262a")}[name]
            return rect(0, 0, w, h, c) + rect(10, 10, w - 20, h - 20, "none", 0, 0, 0.8, f'stroke="{d}" stroke-width="2"') + rect(28, 46, w - 56, 10, d, 1, 0, 0.9) + rect(44, 64, w - 88, 6, d, 1, 0, 0.7) + circle(w / 2, 128, 22, d) + circle(w / 2, 128, 17, c)
        if name == "slot":                    # the front of the mailbox: an envelope, times, no name
            return rect(0, 0, w, h, "#ece8df", 6) + rect(16, 20, 62, 42, "none", 3, 0, 1, 'stroke="#a3201b" stroke-width="4"') + line([(18, 23), (47, 46), (76, 23)], "#a3201b", 4) + "".join(words(94, 22 + 12 * k, 88 - 12 * (k % 3), "#2b2e33", 4) for k in range(4)) + words(18, 82, 160, "#2b2e33", 5)
        if name == "chart":                   # what Bram looks up: a line of sight, a band plan
            s = rect(0, 0, w, h, "#e9ecea") + '<path d="M14 118 L40 98 L62 108 L92 74 L120 96 L150 70 L186 92 V126 H14Z" fill="#8b9a86"/>' + line([(20, 62), (180, 50)], "#a3201b", 2) + '<ellipse cx="100" cy="56" rx="80" ry="12" fill="#4d7391" opacity="0.25"/>' + words(14, 22, 90, ink, 5)
            return s + "".join(rect(18 + 18 * k, 220 - 9 * ((k * 5) % 7) - 14, 12, 9 * ((k * 5) % 7) + 14, "#4d7391") for k in range(9)) + words(18, 232, 160)
        if name.startswith("photo"):
            top, low = {"photo1": ("#9db7c4", "#5d6b4e"), "photo2": ("#d3b79d", "#3f5563"), "photo3": ("#c8cfd2", "#6d5648")}[name]
            return rect(0, 0, w, h, "#f2efe7") + rect(6, 6, w - 12, h - 12, top) + f'<path d="M6 {h * 0.62} Q{w * 0.3} {h * 0.4} {w * 0.55} {h * 0.58} T{w - 6} {h * 0.5} V{h - 6} H6Z" fill="{low}"/>' + circle(w * 0.4, h * 0.6, 9, "#2b2e33") + rect(w * 0.4 - 9, h * 0.66, 18, 26, "#2b2e33", 7)
        if name == "vent":
            return rect(0, 0, w, h, "#c3c6c5") + "".join(rect(6, 6 + 8 * k, w - 12, 4, "#2b2e33", 1) for k in range(7))
        if name == "tag":
            return rect(0, 0, w, h, "#efebe1", 3) + script(12, 30, 76, ink, 1, 10, 2.4)
        if name == "map":                     # Belgium, its provinces, and the links of an imaginary mesh
            shapes = json.loads((ROOT / "meshinsight/belgium-boundaries.json").read_text(encoding="utf-8"))["features"]
            at = lambda lon, lat: (34 + (lon - 2.54) * 128, 34 + (51.51 - lat) * 200)
            s = rect(0, 0, w, h, "#dfe3dd")
            tints = ["#c9cfb8", "#d7cdb4", "#bccabb", "#cfc3b0", "#c3cdc6", "#d9d2bd", "#b9c6b1", "#cdc9ae", "#c6bda8", "#d2d5c3", "#bfc9ba"]
            for k, shape in enumerate(shapes):
                for rings in shape["geometry"]["coordinates"]:
                    s += f'<path d="{"".join("M" + "L".join("%.1f %.1f" % at(*p) for p in ring[::3] + ring[-1:]) + "Z" for ring in rings)}" fill="{tints[k % len(tints)]}" stroke="#7c7a68" stroke-width="1.6" fill-rule="evenodd"/>'
            towns = [(4.35, 50.85), (4.40, 51.22), (3.72, 51.05), (3.22, 51.21), (5.57, 50.63), (4.87, 50.46), (4.44, 50.41), (3.95, 50.45), (4.70, 50.88), (5.34, 50.93), (5.81, 49.68), (5.72, 50.0), (3.39, 50.61), (4.99, 50.22), (2.92, 51.22)]
            for a in range(len(towns)):
                for b in sorted(range(len(towns)), key=lambda b: math.dist(at(*towns[a]), at(*towns[b])))[1:4]:
                    s += line([at(*towns[a]), at(*towns[b])], "#a3201b", 1.3, 'opacity="0.55"')
            s += "".join(circle(*at(*t), 5.5 if k else 8, "#a3201b") + circle(*at(*t), 2.2 if k else 3.4, "#f0ede5") for k, t in enumerate(towns))
            return s + rect(26, 330, 130, 92, "#efebe1", 0, 0, 0.9) + "".join(circle(42, 350 + 18 * k, 4, c) + words(54, 348 + 18 * k, 80) for k, c in enumerate(("#a3201b", "#4d7391", "#2f4a3d", "#7c7a68"))) + rect(3, 3, w - 6, h - 6, "none", 0, 0, 1, 'stroke="#7c7a68" stroke-width="3"')
        raise KeyError(name)

    shine = {"keys": 0.45, "keys2": 0.4, "lid": 0.35, "scope": 0.4, "rack": 0.4, "clock": 0.6, "phone": 0.08, "tablet": 0.08, "rug": 1.0, "slot": 0.3, "switch": 0.4}
    for name, (x, y, w, h) in CELLS.items():
        if name in SCANS:
            continue
        big = 1.2 if name in ("map", "lid") else 1                 # drawn for a smaller cell
        c, q, m = PAINT[name[1:]] if name[0] == "@" else ("", shine.get(name, 0.88), 0)
        body = (rect(-4, -4, w + 8, h + 8, c) + rect(-4, -4, w + 8, h + 8, "#000", extra='filter="url(#wear)"')) if c else draw(name, w / big, h / big)
        colour.append(f'<svg x="{x - 4}" y="{y - 4}" width="{w + 8}" height="{h + 8}" viewBox="{-4 if c else 0} {-4 if c else 0} {w + 8 if c else w / big} {h + 8 if c else h / big}" preserveAspectRatio="none">{body}</svg>')
        rough.append(f'<rect x="{x - 4}" y="{y - 4}" width="{w + 8}" height="{h + 8}" fill="rgb(255,{round(255 * q)},{255 * m})"/>')
    wear = '<filter id="wear" x="0" y="0" width="1" height="1"><feTurbulence type="fractalNoise" baseFrequency="0.09" numOctaves="4" seed="7"/><feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0.24 0 0 0 -0.095"/></filter>'
    head = f'<svg xmlns="http://www.w3.org/2000/svg" width="{SHEET}" height="{SHEET}">'
    return f"{head}<defs>{wear}</defs>{''.join(colour)}</svg>", f"{head}{''.join(rough)}</svg>"


def magick(*args) -> None:
    subprocess.run(["magick", *map(str, args)], check=True)


def printed(work: Path) -> None:
    out = work / "tex"
    out.mkdir(parents=True, exist_ok=True)
    for name, body in zip(("props", "props-orm"), drawn()):
        (out / f"{name}.svg").write_text(body, encoding="utf-8")
        magick(out / f"{name}.svg", "-alpha", "off", out / f"{name}.png")
    #  a pillow in the room's own colours instead of orange and yellow; a paler box
    tune = {"pillow": ["-modulate", "85,42,195"], "box": ["-modulate", "95,72"]}
    for picture, part in (("props", "diff"), ("props-orm", "arm")):
        jobs = []
        for cell, (folder, stem, size) in SCANS.items():
            x, y, w, h = CELLS[cell]
            file = work / "raw/m" / folder / "textures" / f"{stem}_{part}_1k.jpg"
            if not file.exists():
                file = next(iter((work / "raw/m" / folder / "textures").glob(f"{stem}_rough*_1k.jpg")))
            jobs += ["(", file, "-resize", f"{w + 8}x{h + 8}!", *(tune.get(cell, []) if part == "diff" else ["-channel", "R", "-evaluate", "set", "100%", "+channel"]), ")", "-geometry", f"+{x - 4}+{y - 4}", "-composite"]
        magick(out / f"{picture}.png", *jobs, "-depth", "8", out / f"{picture}.png")
    scan = work / "raw/a"
    #  oak, a little paler and less red than the scan; the shade between bricks goes into their colour, since baked light cannot see it
    magick(scan / "WoodFloor053/WoodFloor053_2K-JPG_Color.jpg", "-modulate", "110,92,101", "-brightness-contrast", "0x-10", "-resize", "1024x1024", out / "floor.png")
    magick(scan / "WoodFloor053/WoodFloor053_2K-JPG_NormalGL.jpg", "-resize", "512x512", out / "floor-n.png")
    magick(scan / "Bricks060/Bricks060_2K-JPG_Color.jpg", "(", scan / "Bricks060/Bricks060_2K-JPG_AmbientOcclusion.jpg", "-level", "0%,100%,0.8", ")", "-compose", "multiply", "-composite", "-resize", "1024x1024", out / "brick.png")
    magick(scan / "Bricks060/Bricks060_2K-JPG_NormalGL.jpg", "-resize", "512x512", out / "brick-n.png")
    magick(work / "raw/t/oak_veneer_01/diff.jpg", "-modulate", "104,88", "-resize", "1024x1024", out / "wood.png")
    #  cloth keeps its weave only: its colour is painted on the mesh
    magick(work / "raw/t/poly_wool_herringbone/diff.jpg", "-colorspace", "Gray", "-normalize", "-level", "0%,100%,1.5", "+level", "45%,100%", "-resize", "512x512", "-colorspace", "sRGB", out / "cloth.png")
    magick(work / "raw/t/poly_wool_herringbone/nor.jpg", "-resize", "512x512", out / "cloth-n.png")



# ---------------------------------------------------------------- shapes
try:
    import bpy
    import numpy as np
    from mathutils import Matrix, Vector
    from mathutils.bvhtree import BVHTree
except ImportError:                       # the plain Python steps
    bpy = None

#  cloth and wood are one picture each, multiplied by a colour (linear) painted on the mesh
WOODS = {"oak": (1, 1, 1), "pale oak": (1.12, 1.1, 1.06), "walnut": (0.36, 0.27, 0.22), "beam": (0.8, 0.72, 0.64), "smoked": (0.55, 0.46, 0.38)}
CLOTHS = {"linen": (0.62, 0.57, 0.48), "slate": (0.10, 0.125, 0.145), "moss": (0.17, 0.2, 0.13), "clay": (0.42, 0.19, 0.12), "denim": (0.09, 0.14, 0.21), "wool": (0.33, 0.31, 0.28),
          "char": (0.055, 0.058, 0.062), "sand": (0.5, 0.41, 0.3), "berry": (0.23, 0.07, 0.085)}
TILE = {"floor": 1.8, "brick": 1.05, "wood": 1.83, "cloth": 0.27}
PARTS: dict[tuple[str, str], list] = {}   # (node, material) -> pieces
PIVOTS: dict[str, "Matrix"] = {}
ANCHORS: dict[str, tuple] = {}
STATE = {"node": "room", "dens": 1.0}
STACK = []
DICE = random.Random(7)


class at:
    """Everything made inside is moved: `with at(x, y, z, turn): box(...)`. turn is about y, tilt about x, roll about z, degrees."""

    def __init__(self, x=0.0, y=0.0, z=0.0, turn=0.0, tilt=0.0, roll=0.0, scale=1.0):
        r = math.radians
        self.m = Matrix.Translation((x, y, z)) @ Matrix.Rotation(r(turn), 4, "Y") @ Matrix.Rotation(r(tilt), 4, "X") @ Matrix.Rotation(r(roll), 4, "Z") @ Matrix.Scale(scale, 4)

    def __enter__(self):
        STACK.append(here() @ self.m)

    def __exit__(self, *_):
        STACK.pop()


class using:
    """A node of its own (`node`, its origin is where we are), or a finer or coarser light map (`dens`)."""

    def __init__(self, **state):
        self.state = state

    def __enter__(self):
        self.old = dict(STATE)
        STATE.update(self.state)
        if "node" in self.state:
            PIVOTS[self.state["node"]] = here()

    def __exit__(self, *_):
        STATE.clear()
        STATE.update(self.old)


def here():
    return STACK[-1] if STACK else Matrix()


def anchor(name, x=0.0, y=0.0, z=0.0, turn=0.0, **extras):
    ANCHORS[name] = (here() @ at(x, y, z, turn).m, extras)


def cell_uv(name, uv):
    """0..1 in a cell (v up) -> 0..1 in the atlas (v up)."""
    x, y, w, h = CELLS[name]
    uv = np.asarray(uv, float)
    return np.stack([(x + uv[..., 0] * w) / SHEET, 1 - (y + (1 - uv[..., 1]) * h) / SHEET], -1)


def emit(v, t, skin, uv=None, crease=42.0, material=None, out=True, chart=None):
    """Triangles in the present place. skin: a paint, a wood, a cloth, floor or brick; uv: (triangles, 3, 2) instead of a projection;
    chart: the same for the light map, in metres, when the shape knows how it unrolls."""
    v, t = np.asarray(v, float).reshape(-1, 3), np.asarray(t, int).reshape(-1, 3)
    chart = np.full((len(t), 3, 2), np.nan) if chart is None else np.asarray(chart, float)
    p = v[t]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    if out and ((p.mean(1) - v.mean(0)) * n).sum() < 0:          # closed shapes face outwards
        t = t[:, ::-1]
        p, n, chart = v[t], -n, chart[:, ::-1]
        uv = None if uv is None else np.asarray(uv)[:, ::-1]
    kind = material or ("lamp" if STATE["node"].startswith("lamp.") else "wood" if skin in WOODS else "cloth" if skin in CLOTHS else skin if skin in TILE else "props")
    tint = np.array(WOODS.get(skin) or CLOTHS.get(skin) or (1, 1, 1), float)
    if uv is None:
        flat = np.abs(n).argmax(1)
        size = np.ptp(v, 0)
        order = [(1, 2), (0, 2), (0, 1)] if kind not in TILE else [tuple(sorted({0, 1, 2} - {k}, key=lambda a: size[a])) for k in range(3)]    # the grain runs along the piece (v)
        if kind in TILE and kind not in ("wood", "cloth"):
            order = [(2, 1), (0, 2), (0, 1)]
        ax = np.array(order)[flat]
        uv = np.stack([np.take_along_axis(p, ax[:, None, None, k].repeat(3, 1), 2)[..., 0] for k in (0, 1)], -1)
        if kind not in TILE:
            big = max(size.max(), 1e-6)
            uv = cell_uv(f"@{skin}", np.clip((uv - v.mean(0)[ax][:, None]) / big * 0.96 + 0.5, 0.01, 0.99))
        else:
            uv = uv / TILE[kind] + (np.array([DICE.random(), DICE.random()]) if kind in ("wood", "cloth") else 0)
    m = np.array(here())
    PARTS.setdefault((STATE["node"], kind), []).append({
        "v": v @ m[:3, :3].T + m[:3, 3], "t": t, "uv": np.asarray(uv, float), "chart": chart, "crease": crease, "dens": STATE["dens"], "tint": np.broadcast_to(tint, (len(v), 3)) if tint.ndim == 1 else tint})
    return PARTS[(STATE["node"], kind)][-1]


def box(c, s, skin, b=None, turn=0.0, tilt=0.0, roll=0.0, uv=None):
    """A box with softened edges, centre and size."""
    h = np.array(s, float) / 2
    b = min(0.003, 0.2 * h.min()) if b is None else min(b, 0.9 * h.min())
    v, face = [], []
    if b <= 0:
        v = [(sx * h[0], sy * h[1], sz * h[2]) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
        i = lambda sx, sy, sz, k=0: (sx > 0) * 4 + (sy > 0) * 2 + (sz > 0)
    else:
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    sg = np.array((sx, sy, sz))
                    for k in range(3):
                        q = h - b
                        q[k] = h[k]
                        v.append(tuple(sg * q))
        i = lambda sx, sy, sz, k=0: ((sx > 0) * 4 + (sy > 0) * 2 + (sz > 0)) * 3 + k
    v, side = np.array(v), []

    def quad(*ids):
        a, bb, cc = v[ids[0]], v[ids[1]], v[ids[2]]
        ids = ids if np.dot(np.cross(bb - a, cc - a), v[list(ids)].mean(0)) > 0 else ids[::-1]
        for q in ((0, 1, 2), (0, 2, 3))[: len(ids) - 2]:
            face.append([ids[k] for k in q])
            side.append(flat)                                    # an edge has the light of a side it touches: it is thinner than a pixel
    for k in range(3):
        for sg in (-1, 1):
            flat = k, sg
            e = lambda a, c: i(*[sg if j == k else (a if j == (k + 1) % 3 else c) for j in range(3)], k)
            quad(e(-1, -1), e(1, -1), e(1, 1), e(-1, 1))
    if b > 0:
        for k in range(3):                 # the twelve edges run along k
            for a in (-1, 1):
                for c2 in (-1, 1):
                    flat = max((((k + 1) % 3, a), ((k + 2) % 3, c2)), key=lambda f: (f[1], f[0] == 1))
                    e = lambda s0, f: i(*[s0 if j == k else (a if j == (k + 1) % 3 else c2) for j in range(3)], f)
                    quad(e(-1, (k + 1) % 3), e(1, (k + 1) % 3), e(1, (k + 2) % 3), e(-1, (k + 2) % 3))
        for sx in (-1, 1):
            for sy in (-1, 1):
                for sz in (-1, 1):
                    flat = 1, sy
                    quad(i(sx, sy, sz, 0), i(sx, sy, sz, 1), i(sx, sy, sz, 2))
    with at(*c, turn, tilt, roll):
        return emit(v, face, skin, crease=60, uv=uv, chart=[[(v[q][(k + 1) % 3] + 100 * k, v[q][(k + 2) % 3] + 100 * sg) for q in f] for f, (k, sg) in zip(face, side)])


def loft(rows, skin, caps=True, closed=True, crease=42.0, uv=None, out=True):
    """Rings of points, joined one to the next. The light map unrolls them, with one seam."""
    rows = [np.asarray(r, float) for r in rows]
    n, v, t, chart = len(rows[0]), np.concatenate(rows), [], []
    round_ = [np.linalg.norm(np.diff(np.concatenate([q, q[:1]]), axis=0), axis=1).sum() for q in rows]
    up = np.cumsum([0] + [np.linalg.norm(b - a, axis=1).mean() for a, b in zip(rows, rows[1:])])
    flat = lambda i, k: ((k / n - 0.5) * round_[i], up[i])
    for i in range(len(rows) - 1):
        for k in range(n if closed else n - 1):
            a, b, c, d = i * n + k, i * n + (k + 1) % n, (i + 1) * n + (k + 1) % n, (i + 1) * n + k
            t += [(a, b, c), (a, c, d)]
            chart += [(flat(i, k), flat(i, k + 1), flat(i + 1, k + 1)), (flat(i, k), flat(i + 1, k + 1), flat(i + 1, k))]
    if caps:
        for ring, o in ((0, 1), (len(rows) - 1, -1)):
            q = rows[ring] - rows[ring].mean(0)
            x = q[0] / max(np.linalg.norm(q[0]), 1e-9)
            z = np.cross(q, np.roll(q, -1, 0)).sum(0)
            disc = np.stack([q @ x, q @ np.cross(z / max(np.linalg.norm(z), 1e-9), x)], 1) + (50 + 50 * o, 100)
            for k in range(1, n - 1):
                t.append((ring * n, ring * n + k + 1, ring * n + k)[::o])
                chart.append(disc[[0, k + 1, k][::o]])
    keep = [k for k, x in enumerate(t) if np.linalg.norm(np.cross(v[x[1]] - v[x[0]], v[x[2]] - v[x[0]])) > 1e-12]
    return emit(v, [t[k] for k in keep], skin, crease=crease, uv=uv, out=out, chart=[chart[k] for k in keep])


def lathe(profile, skin, seg=16, base=(0, 0, 0), axis=(0, 1, 0), crease=42.0, caps=True, out=True):
    """(height, radius) turned around the axis."""
    z = Vector(axis).normalized()
    x = z.orthogonal().normalized()
    y = z.cross(x)
    ring = [x * math.cos(2 * math.pi * k / seg) + y * math.sin(2 * math.pi * k / seg) for k in range(seg)]
    return loft([[Vector(base) + z * h + d * max(r, 1e-4) for d in ring] for h, r in profile], skin, caps, crease=crease, out=out)


def vase(profile, skin, seg=28, n=3, **more):
    """A lathe through a few (height, radius), smoothly."""
    return lathe([(p.x, p.y) for p in curve([(h, r, 0) for h, r in profile], n)], skin, seg, out=False, **more)


def curve(points, n=6):
    """A smooth line through a few points (Catmull-Rom)."""
    p = [Vector(q) for q in points]
    p = [2 * p[0] - p[1], *p, 2 * p[-1] - p[-2]]
    return [0.5 * (2 * p[i] + (p[i + 1] - p[i - 1]) * t + (2 * p[i - 1] - 5 * p[i] + 4 * p[i + 1] - p[i + 2]) * t ** 2 + (3 * p[i] - p[i - 1] - 3 * p[i + 1] + p[i + 2]) * t ** 3)
            for i in range(1, len(p) - 2) for t in (k / n for k in range(n))] + [p[-2]]


def tube(points, r, skin, seg=6, caps=True):
    pts = [Vector(p) for p in points]
    rows, x = [], None
    for i, p in enumerate(pts):
        d = (pts[min(i + 1, len(pts) - 1)] - pts[max(i - 1, 0)]).normalized()
        x = (d.orthogonal() if x is None else x - d * x.dot(d)).normalized()
        y = d.cross(x)
        q = r(i / max(1, len(pts) - 1)) if callable(r) else r
        rows.append([p + (x * math.cos(a) + y * math.sin(a)) * q for a in (2 * math.pi * k / seg for k in range(seg))])
    return loft(rows, skin, caps, crease=80)


def extrude(shape, depth, skin, crease=42.0):
    """A flat outline (x, y), `depth` thick along z, centred."""
    a = [(x, y, depth / 2) for x, y in shape]
    return loft([a, [(x, y, -depth / 2) for x, y in shape]], skin, crease=crease)


def cushion(c, s, skin, puff=0.25, n=8, power=5.0, wave=0.012, seed=0, turn=0.0, tilt=0.0, roll=0.0, shape=None):
    """A soft box: its sides are full, its corners round, its surface uneven."""
    g = np.linspace(-1, 1, n + 1)
    g = np.sign(g) * np.abs(g) ** 0.8
    v, t = [], []
    for k in range(3):
        for sg in (-1, 1):
            o = len(v)
            for a in g:
                for b in g:
                    q = [0, 0, 0]
                    q[k], q[(k + 1) % 3], q[(k + 2) % 3] = sg, a, b
                    v.append(q)
            for i in range(n):
                for j in range(n):
                    a, b = o + i * (n + 1) + j, o + (i + 1) * (n + 1) + j
                    quad = (a, b, b + 1, a + 1) if sg > 0 else (a, a + 1, b + 1, b)
                    t += [(quad[0], quad[1], quad[2]), (quad[0], quad[2], quad[3])]
    v, t = np.array(v, float), np.array(t)
    side = np.arange(6).repeat(2 * n * n)
    chart = np.stack([np.take_along_axis(v[t], ((side // 2 + q) % 3)[:, None, None].repeat(3, 1), 2)[..., 0] * np.array(s)[(side // 2 + q) % 3][:, None] / 2 for q in (1, 2)], -1) + 100 * side[:, None, None]
    _, first, same = np.unique(np.round(v, 6), axis=0, return_index=True, return_inverse=True)
    v, t = v[first], same.reshape(-1)[t]
    v /= (np.abs(v) ** power).sum(1, keepdims=True) ** (1 / power)
    r = np.random.default_rng(seed)
    f, ph = r.uniform(2, 6, (4, 3)), r.uniform(0, 6.3, 4)
    bump = np.sin(v @ f.T + ph).sum(1) * wave
    h = np.array(s, float) / 2
    thin = int(h.argmin())
    full = np.prod([np.cos(v[:, k] * math.pi / 2 * 0.9) for k in range(3) if k != thin], 0)
    v = v * h
    v[:, thin] *= 1 + puff * full
    v += (v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-6)) * bump[:, None] * min(1, h.min() * 8)
    if shape:
        v = np.array([shape(*q) for q in v])
    with at(*c, turn, tilt, roll):
        return emit(v, t, skin, crease=80, chart=chart)


def sheet(name, w, h, curl=0.0, part=(0, 0, 1, 1), n=1, skin="props"):
    """A printed sheet, upright, facing +z, centred; part: which piece of the picture (x0, y0, x1, y1 from the top left)."""
    m = max(1, n)
    g = [i / m for i in range(m + 1)]
    v = [((a - 0.5) * w, (b - 0.5) * h, curl * ((2 * a - 1) ** 2 * 0.8 + (2 * b - 1) ** 2 * 0.4 + (a * b) * 0.6)) for b in g for a in g]
    t, uv = [], []
    for j in range(m):
        for i in range(m):
            a = j * (m + 1) + i
            for tri in ((a, a + 1, a + m + 2), (a, a + m + 2, a + m + 1)):
                t.append(tri)
                uv.append([(part[0] + (part[2] - part[0]) * (q % (m + 1)) / m, 1 - part[3] + (part[3] - part[1]) * (q // (m + 1)) / m) for q in tri])
    return emit(v, t, "paper", cell_uv(name, uv), crease=80, out=False)


def lay(name, w, h, x, y, z, turn=0.0, curl=0.004, n=2, **more):
    """A sheet lying on something."""
    with at(x, y + 0.0012, z, turn, -90):
        sheet(name, w, h, curl, n=n, **more)


def pile(x, y, z, turn, thick, top, size=(0.21, 0.297), loose=3, skin="paper", mess=4.0):
    """Paper, not quite squared up."""
    h = 0.0
    while h < thick:
        q = min(thick - h, DICE.uniform(0.008, 0.02))
        box((x + DICE.uniform(-1, 1) * 0.0012 * mess, y + h + q / 2, z + DICE.uniform(-1, 1) * 0.0012 * mess), (size[0], q, size[1]), skin, 0.0006, turn + DICE.uniform(-mess, mess) * 0.5)
        h += q
    for k in range(loose):
        lay(top if k == loose - 1 else "text1", *size, x + DICE.uniform(-1, 1) * 0.003 * mess, y + thick + 0.0012 * k, z + DICE.uniform(-1, 1) * 0.003 * mess, turn + DICE.uniform(-mess, mess), 0.002 + 0.002 * k)


def book(k, h, d, w, lean=0.0, print_="spines", count=30):
    """A standing book, its spine at z = 0 facing +z, its left edge at x = 0. k: which spine."""
    hue = {0: "wine", 1: "sky", 2: "teal", 3: "grey", 4: "dark", 5: "rust", 6: "terracotta", 7: "green"}[k % 8]
    with at(0, 0, 0, 0, 0, lean):
        with at(w / 2, h / 2, 0.0):
            sheet(print_, w, h, part=(k % count / count, 0, (k % count + 1) / count, 1))
        box((w / 2, h / 2, -d / 2 - 0.0005), (w, h, d), hue, 0)
        box((w / 2, h / 2 + 0.0006, -d / 2 - 0.004), (w - 0.005, h - 0.002, d - 0.004), "paper", 0)


def books(x0, x1, y, z, seed=0, tall=(0.19, 0.26), deep=0.16, gap=0.12):
    """A shelf of books from x0 to x1, with a leaning one and a hole here and there."""
    r = random.Random(seed)
    x, k = x0, r.randrange(30)
    while x < x1 - 0.045:
        w, h = r.uniform(0.016, 0.042), r.uniform(*tall)
        lean = r.choice([0, 0, 0, 0, 0, 0, -r.uniform(4, 11)])
        if lean:
            x += h * math.sin(math.radians(-lean)) * 0.0
        with at(x, y, z + r.uniform(-0.012, 0.004)):
            book(k, h, min(deep, h * 0.72), w, lean)
        x += w + 0.001 + (h * math.sin(math.radians(-lean)) if lean else 0)
        k = (k + r.choice([1, 1, 3, 7, 11])) % 30
        if r.random() < gap * 0.35:
            x += r.uniform(0.03, 0.1)


SCANNED: dict[str, list] = {}


def scan(cell, folder, tris, nodes=None, skip=(), material=None, crease=60.0, mats=None, move=None):
    """A scanned thing, thinned to about `tris` triangles; nodes: parts of these names only."""
    key = f"{folder}"
    if key not in SCANNED:
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(WORK / "raw/m" / folder / f"{folder}_1k.gltf"), loglevel=50)
        SCANNED[key] = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        for o in SCANNED[key]:
            o.hide_render = True
    objects = [o for o in SCANNED[key] if (nodes is None or any(n in o.name for n in nodes)) and not any(n in o.name for n in skip)]
    total = sum(len(p.vertices) - 2 for o in objects for p in o.data.polygons)
    turn = Matrix.Rotation(math.radians(-90), 4, "X")             # z up -> y up
    for o in objects:
        name = f"thin{len(bpy.data.objects)}"
        copy = bpy.data.objects.new(name, o.data)
        bpy.context.scene.collection.objects.link(copy)
        d = copy.modifiers.new("thin", "DECIMATE")
        d.ratio, d.use_collapse_triangulate = min(1.0, tris / total), True
        bpy.context.view_layer.update()
        mesh = copy.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
        mesh.calc_loop_triangles()
        m = np.array(turn @ o.matrix_world)
        v = np.array([w.co for w in mesh.vertices]) @ m[:3, :3].T + m[:3, 3]
        if move:
            v = move(o.name, v)
        keep = [q for q in mesh.loop_triangles if mats is None or any(s in o.data.materials[q.material_index].name for s in mats)]
        uv = np.array([[mesh.uv_layers[0].data[i].uv[:] for i in q.loops] for q in keep]).reshape(-1, 3, 2)
        uv -= np.floor(uv.mean(1, keepdims=True))
        if keep:
            emit(v, [q.vertices[:] for q in keep], cell, cell_uv(cell, np.clip(uv, 0, 1)), crease, material or "props", out=False)
        bpy.data.objects.remove(copy)

# ---------------------------------------------------------------- the shell
X0, X1 = LAYOUT["room"]["x"]
Z0, Z1 = LAYOUT["room"]["z"]
TOP, EDGE, EAVE = LAYOUT["room"]["height"], -1.9, 3.06          # the ceiling, where the glass roof starts, how low it ends
WINDOWS = ((-2.35, 0.82, 5), (1.28, 4.45, 5))                   # x from, x to, panes across
SILL, HEAD = 0.8, 2.9


def panel(corner, u, v, w, h, skin, holes=(), step=0.6, vary=0.05):
    """A flat wall, floor or ceiling with holes, its colour a little uneven. u x v is the side one sees."""
    cuts = lambda size, extra: sorted({round(x, 4) for x in [i * size / max(1, round(size / step)) for i in range(max(1, round(size / step)) + 1)] + [e for e in extra if 0 < e < size]})
    a, b = cuts(w, [x for q in holes for x in q[:2]]), cuts(h, [x for q in holes for x in q[2:]])
    c, u, v = np.array(corner, float), np.array(u, float), np.array(v, float)
    p = np.array([c + u * x + v * y for y in b for x in a])
    t = []
    for j in range(len(b) - 1):
        for i in range(len(a) - 1):
            x, y = (a[i] + a[i + 1]) / 2, (b[j] + b[j + 1]) / 2
            if not any(q[0] < x < q[1] and q[2] < y < q[3] for q in holes):
                k = j * len(a) + i
                t += [(k, k + 1, k + len(a) + 1), (k, k + len(a) + 1, k + len(a))]
    part = emit(p, t, skin, out=False)
    if skin in TILE:
        shade = 1 + vary * (np.sin(p @ np.array((1.3, 2.1, 0.9))) + np.sin(p @ np.array((-0.7, 0.8, 1.9)) + 2)) - vary
        warm = {"brick": np.array((1.0, 0.965, 0.915)), "floor": np.array((1.0, 1.0, 1.0))}[skin]
        part["tint"] = shade[:, None] * warm
    return part


def shell():
    w, d = X1 - X0, Z1 - Z0
    with using(dens=1.7):
        panel((X0, 0, Z1), (1, 0, 0), (0, 0, -1), w, d, "floor")
    door = LAYOUT["door"]["z"]
    with using(dens=0.8):
        # left: the way in; right: whole; back: brick around two windows
        panel((X0, 0, Z1), (0, 0, -1), (0, 1, 0), d, EAVE, "brick", [(Z1 - door[1], Z1 - door[0], 0, 2.12)])
        panel((X1, 0, Z0), (0, 0, 1), (0, 1, 0), d, EAVE, "brick")
        panel((X0, 0, Z0), (1, 0, 0), (0, 1, 0), w, EAVE, "brick", [(a - X0, b - X0, SILL, HEAD) for a, b, _ in WINDOWS])
        for x, o in ((X0, 1), (X1, -1)):
            pts = [(x, EAVE, Z1), (x, EAVE, EDGE), (x, TOP, EDGE), (x, TOP, Z1), (x, EAVE, Z0)]
            emit(pts, [t[::o] for t in ((0, 1, 2), (0, 2, 3), (1, 4, 2))], "brick", out=False)["tint"] = np.full((5, 3), (0.95, 0.915, 0.87))
    with using(dens=0.55):
        panel((X0, TOP, EDGE), (1, 0, 0), (0, 0, 1), w, Z1 - EDGE, "plaster", step=9)
        for x in (-4.0, -2.0, 0.0, 2.0, 4.0):
            box((x + DICE.uniform(-0.04, 0.04), TOP - 0.09, (Z1 + EDGE) / 2 + 0.05), (0.11, 0.18, Z1 - EDGE - 0.1), "beam", 0.008)
    # the steel beam that carries the glass roof, its bars and its glass
    for y, h, z in ((TOP - 0.01, 0.02, 0.16), (TOP - 0.11, 0.18, 0.014), (TOP - 0.21, 0.02, 0.16)):
        box((0, y, EDGE), (w, h, z), "steel", 0.002)
    slope = math.degrees(math.atan2(TOP - EAVE, EDGE - Z0))
    run = math.hypot(TOP - EAVE, EDGE - Z0)
    for i in range(13):
        x = X0 + 0.02 + i * (w - 0.04) / 12
        box((x, (TOP + EAVE) / 2 - 0.02, (EDGE + Z0) / 2), (0.035, 0.09, run), "steel", 0.003, tilt=-slope)
    box((0, (TOP + EAVE) / 2 - 0.02, (EDGE + Z0) / 2), (w, 0.05, 0.03), "steel", 0.003, tilt=-slope)
    emit([(X0, EAVE + 0.02, Z0), (X1, EAVE + 0.02, Z0), (X1, TOP + 0.02, EDGE), (X0, TOP + 0.02, EDGE)], [(0, 1, 2), (0, 2, 3)], "gloss", material="glass", out=False)
    box((0, EAVE - 0.05, Z0 + 0.02), (w, 0.1, 0.05), "steel", 0.003)
    # skirting
    for x, z, sx, sz in ((X0 + 0.009, (door[1] + Z1) / 2 + 0.03, 0.018, Z1 - door[1] - 0.06), (X1 - 0.009, (Z0 + Z1) / 2, 0.018, d), (0, Z0 + 0.009, w, 0.018), (X0 + 0.009, (Z0 + door[0]) / 2 - 0.03, 0.018, door[0] - Z0 - 0.06)):
        box((x, 0.05, z), (sx, 0.1, sz), "white", 0.003)
    for a, b, panes in WINDOWS:
        window(a, b, panes)


def window(a, b, panes, rows=4, deep=0.2):
    """A steel window in a brick wall: white reveals, an oak sill, small panes, one casement that opens."""
    w, h, back = b - a, HEAD - SILL, Z0 - deep
    with using(dens=0.7):
        emit([(a, SILL, Z0), (a, SILL, back), (a, HEAD, back), (a, HEAD, Z0)], [(0, 2, 1), (0, 3, 2)], "white", out=False)
        emit([(b, SILL, back), (b, SILL, Z0), (b, HEAD, Z0), (b, HEAD, back)], [(0, 2, 1), (0, 3, 2)], "white", out=False)
        emit([(a, HEAD, Z0), (a, HEAD, back), (b, HEAD, back), (b, HEAD, Z0)], [(0, 1, 2), (0, 2, 3)], "white", out=False)
    with using(dens=1.2):
        box(((a + b) / 2, SILL - 0.005, Z0 - deep / 2 + 0.05), (w + 0.06, 0.035, deep + 0.12), "pale oak", 0.004)
    z = back + 0.03
    for x in (a + 0.02, b - 0.02):
        box((x, (SILL + HEAD) / 2, z), (0.045, h, 0.05), "steel", 0.003)
    for y in (SILL + 0.035, HEAD - 0.02):
        box(((a + b) / 2, y, z), (w, 0.045, 0.05), "steel", 0.003)
    for i in range(1, panes):
        wide = 0.05 if i in (1, panes - 1) else 0.024
        box((a + w * i / panes, (SILL + HEAD) / 2, z), (wide, h - 0.05, 0.04 if wide > 0.03 else 0.03), "steel", 0.002)
    for j in range(1, rows):
        box(((a + b) / 2, SILL + h * j / rows, z), (w - 0.05, 0.05 if j == rows - 1 else 0.024, 0.032), "steel", 0.002)
    x = a + w / panes
    box((x + 0.012, 1.62, z + 0.035), (0.014, 0.13, 0.014), "brass", 0.004)
    lathe([(0, 0.012), (0.03, 0.012)], "brass", 8, (x + 0.012, 1.68, z + 0.012), (0, 0, 1))
    emit([(a, SILL, z), (b, SILL, z), (b, HEAD, z), (a, HEAD, z)], [(0, 1, 2), (0, 2, 3)], "gloss", material="glass", out=False)


def radiator(x, w=1.5):
    """A white panel radiator under a window."""
    n = int(w / 0.05)
    front = [(-w / 2 + w * (i + a) / n, y) for i in range(n) for a, y in ((0.04, 0.03), (0.14, 0.045), (0.66, 0.045), (0.76, 0.03))]
    with at(x, 0.4, Z0 + 0.09, 0, 90), using(dens=1.8):
        extrude([(-w / 2, -0.045), *front, (w / 2, -0.045)][::-1], 0.52, "white", 30)
    box((x, 0.665, Z0 + 0.09), (w + 0.01, 0.012, 0.105), "white", 0.003)
    for k in (-1, 1):
        box((x + k * (w / 2 + 0.003), 0.4, Z0 + 0.09), (0.008, 0.52, 0.1), "white", 0.002)
    tube(curve([(x - w / 2 - 0.02, 0.18, Z0 + 0.09), (x - w / 2 - 0.07, 0.17, Z0 + 0.09), (x - w / 2 - 0.075, 0.1, Z0 + 0.09), (x - w / 2 - 0.075, 0.0, Z0 + 0.09)], 4), 0.009, "white")
    lathe([(0, 0.018), (0.012, 0.021), (0.05, 0.021), (0.06, 0.014)], "white", 12, (x - w / 2 - 0.05, 0.18, Z0 + 0.09), (-1, 0, 0))


def entrance():
    z0, z1 = LAYOUT["door"]["z"]
    w, mid = z1 - z0, (z0 + z1) / 2
    box((X0 + 0.0, 2.155, mid), (0.07, 0.07, w + 0.12), "white", 0.004)
    for z in (z0 - 0.025, z1 + 0.025):
        box((X0 + 0.0, 1.06, z), (0.07, 2.12, 0.07), "white", 0.004)
        box((X0 - 0.03, 1.06, z), (0.012, 2.12, 0.1), "white", 0.002)      # the stop, behind the leaf
    box((X0 - 0.03, 2.1, mid), (0.012, 0.06, w), "white", 0.002)
    # what one sees when it opens: a landing
    with using(dens=0.35):
        panel((X0 - 1.1, 0.0, z0 - 0.3), (0, 0, 1), (0, 1, 0), w + 0.6, 2.3, "plaster", step=9)
        panel((X0, 0.0, z0 - 0.3), (-1, 0, 0), (0, 1, 0), 1.1, 2.3, "plaster", step=9)
        panel((X0 - 1.1, 0.0, z1 + 0.3), (1, 0, 0), (0, 1, 0), 1.1, 2.3, "plaster", step=9)
        panel((X0 - 1.1, 0.0, z1 + 0.3), (1, 0, 0), (0, 0, -1), 1.1, w + 0.6, "terracotta", step=9)
        panel((X0 - 1.1, 2.3, z0 - 0.3), (1, 0, 0), (0, 0, 1), 1.1, w + 0.6, "plaster", step=9)
    with at(X0 + 0.005, 0, z0 + 0.006), using(node="door"):       # hinged at the back, opens into the room
        q = w - 0.012
        for y, h in ((0.13, 0.24), (1.02, 0.14), (2.05, 0.132)):
            box((0, y, q / 2), (0.041, h, q - 0.236), "door", 0.003)
        for z in (0.06, q - 0.06):
            box((0, 1.063, z), (0.042, 2.106, 0.12), "door", 0.003)
        box((0, 0.6, q / 2), (0.018, 0.76, q - 0.2), "door", 0.002)
        for k in (1, 2):                                          # a glazed upper half, wired glass
            box((0, 1.54, 0.12 + (q - 0.24) * k / 3), (0.03, 0.92, 0.022), "door", 0.002)
        box((0, 1.54, q / 2), (0.008, 0.92, q - 0.22), "sky", 0)
        for s in (1, -1):
            lathe([(0, 0.024), (0.008, 0.024), (0.01, 0.01), (0.045, 0.009)], "brass", 12, (s * 0.021, 1.03, q - 0.07), (s, 0, 0))
            tube([(s * 0.06, 1.03, q - 0.075), (s * 0.063, 1.03, q - 0.12), (s * 0.06, 1.028, q - 0.18)], 0.009, "brass", 8)
        box((0.0225, 0.92, q - 0.07), (0.003, 0.05, 0.022), "brass", 0.001)
    with at(X0 + 0.004, 1.12, z1 + 0.3, 90):
        sheet("switch", 0.082, 0.082)
        box((0, 0, 0), (0.084, 0.084, 0.007), "white", 0.002)
    box((X0 + 0.55, 0.008, mid), (0.62, 0.016, 0.95), "char", 0.004)


def mailbox():
    """Red, on the wall, as in any Belgian street; what the post brings and what leaves."""
    x, z = X0, LAYOUT["spots"]["mailbox.in"]["at"][2]
    with at(x, 1.22, z, 90), using(dens=2.0):
        arch = [(-0.2, -0.3), (0.2, -0.3), (0.2, 0.2)] + [(0.2 * math.cos(math.radians(a)), 0.2 + 0.1 * math.sin(math.radians(a))) for a in range(15, 180, 15)] + [(-0.2, 0.2)]
        with at(0, 0, 0.115):
            extrude(arch, 0.23, "mail", 35)
        with at(0, 0.012, 0.13):
            extrude([(px * 1.06, py * 1.02 + (0.012 if py > 0.19 else 0)) for px, py in arch if py > 0.15], 0.28, "mail2", 35)
        box((0, -0.12, 0.234), (0.33, 0.31, 0.012), "mail", 0.004)
        with at(0, 0.0, 0.2412):
            sheet("slot", 0.2, 0.11, part=(0, 0, 1, 1))
        lathe([(0, 0.013), (0.006, 0.012), (0.007, 0.004)], "brass", 12, (0.12, -0.2, 0.24), (0, 0, 1))
        for y in (-0.24, 0.0):
            box((-0.168, y - 0.0, 0.237), (0.012, 0.05, 0.02), "mail2", 0.003)
        box((0, 0.135, 0.231), (0.29, 0.062, 0.006), "gloss", 0.001)                   # the dark of the slot
        box((0, 0.178, 0.242), (0.32, 0.02, 0.028), "mail", 0.004)
        with at(0, 0.166, 0.2375), using(node="flap.in"):
            box((0, -0.03, 0.004), (0.28, 0.058, 0.005), "zinc", 0.0015)
            box((0, -0.054, 0.0085), (0.12, 0.008, 0.008), "zinc", 0.002)
        anchor("mailbox.in", 0, 0.11, 0.25)
    # the box the answers leave by: dark green, a rack for what waits, a light on top
    z = LAYOUT["spots"]["mailbox.out"]["at"][2]
    with at(X1, 1.17, z, -90), using(dens=2.0):
        box((0, 0, 0.13), (0.46, 0.44, 0.26), "green", 0.012)
        box((0, 0.232, 0.135), (0.49, 0.025, 0.285), "green", 0.006)
        box((0, 0.11, 0.258), (0.34, 0.066, 0.006), "gloss", 0.001)
        box((0, 0.153, 0.268), (0.37, 0.018, 0.024), "green", 0.004)
        with at(0, 0.141, 0.2635), using(node="flap.out"):
            box((0, -0.031, 0.004), (0.33, 0.06, 0.005), "brass", 0.0015)
            box((0, -0.056, 0.0085), (0.12, 0.008, 0.008), "brass", 0.002)
        with at(0, -0.07, 0.2615):
            sheet("envelope2", 0.13, 0.087)
        for k in (-1, 1):
            box((k * 0.07, -0.07, 0.262), (0.006, 0.1, 0.006), "brass", 0.001)
        lathe([(0, 0.03), (0.012, 0.03), (0.016, 0.022)], "black", 14, (0.15, 0.245, 0.13))
        with at(0.15, 0.262, 0.13), using(node="lamp.out"):
            lathe([(0, 0.02), (0.02, 0.02), (0.034, 0.014), (0.04, 0.0)], "led", 14)
        for k, n in enumerate(("envelope", "envelope2", "envelope")):
            with at(-0.05 + 0.02 * k, 0.32 - 0.012 * k, 0.09 + 0.03 * k, DICE.uniform(-6, 6), -14):
                sheet(n, 0.2, 0.133)
                box((0, 0, -0.002), (0.2, 0.133, 0.002), "paper", 0)
        for k in range(3):
            tube([(-0.17, 0.245, 0.07 + 0.045 * k), (-0.17, 0.32, 0.07 + 0.045 * k), (0.1, 0.32, 0.07 + 0.045 * k), (0.1, 0.245, 0.07 + 0.045 * k)], 0.003, "black", 5)
        anchor("mailbox.out", 0, 0.11, 0.275)


def owner():
    """The sideboard of the person who runs the site: the tray, and nobody there."""
    x, y, z = LAYOUT["spots"]["tray.owner"]["at"]
    with at(x, 0, Z0 + 0.025), using(dens=1.5):
        w, h, d = 1.36, y - 0.09, 0.42
        box((0, h - 0.0125, d / 2), (w, 0.025, d), "walnut", 0.004)
        box((0, 0.14, d / 2), (w, 0.022, d), "walnut", 0.003)
        for k in (-1, 1):
            box((k * (w / 2 - 0.011), (h + 0.14) / 2, d / 2), (0.022, h - 0.14, d), "walnut", 0.003)
        for k in range(3):
            box(((k - 1) * (w - 0.05) / 3, (h + 0.14) / 2 - 0.006, d - 0.009), ((w - 0.05) / 3 - 0.006, h - 0.185, 0.018), "walnut", 0.003)
            lathe([(0, 0.006), (0.012, 0.006), (0.016, 0.013), (0.024, 0.012), (0.026, 0.004)], "brass", 10, ((k - 1) * (w - 0.05) / 3 + 0.16 * (1 if k < 2 else -1), h - 0.12, d), (0, 0, 1))
        for i in (-1, 1):
            for j in (0.05, d - 0.05):
                tube([(i * (w / 2 - 0.08), 0.13, j), (i * (w / 2 - 0.05), 0.0, j + (0.015 if j > 0.1 else -0.015))], lambda t: 0.019 - 0.007 * t, "walnut", 8)
        with at(0.0, h, 0.23, 2):                                 # the tray
            for dy, dz, s in ((0.006, 0, (0.27, 0.01, 0.35)),):
                box((0, dy, dz), s, "leather", 0.003)
            for k in (-1, 1):
                box((k * 0.131, 0.032, 0), (0.008, 0.06, 0.35), "leather", 0.003)
            box((0, 0.032, -0.171), (0.27, 0.06, 0.008), "leather", 0.003)
            box((0, 0.018, 0.171), (0.27, 0.03, 0.008), "leather", 0.003)
            pile(0, 0.012, -0.01, 1, 0.02, "form", loose=2, mess=2)
            anchor("tray.owner", 0, 0.05, 0.0)
        with at(-0.47, h, 0.17, 14):
            frame("photo1", 0.19, 0.145, stand=True)
        with at(0.42, h, 0.2, 20):
            with at(0, 0, 0, 40):
                mug("navy")
            book_flat(0.18, 0.0, 0.02, 12, "wine", 0.032)
        plant_calathea(-0.24 + 0.0, h, 0.13, 0.62, 30)
    with at(x + 0.02, 1.86, Z0 + 0.012):
        frame("map", 1.12, 0.96)


def frame(name, w, h, skin="pale oak", stand=False, wide=0.022):
    """A picture on a wall (its back at z = 0), or leaning on a sideboard."""
    with at(0, h / 2 + wide if stand else 0, 0, 0, -12 if stand else 0):
        for y in (-1, 1):
            box((0, y * (h + wide) / 2, 0.012), (w + 2 * wide, wide, 0.024), skin, 0.003)
        for x in (-1, 1):
            box((x * (w + wide) / 2, 0, 0.012), (wide, h, 0.024), skin, 0.003)
        with at(0, 0, 0.009):
            sheet(name, w, h)
        if stand:
            box((0, 0, 0.0), (w, h, 0.004), "black", 0)


def book_flat(x, y, z, turn, hue, thick=0.03, size=(0.15, 0.21), cover=None):
    with at(x, y, z, turn):
        box((0, thick / 2, 0), (size[0] - 0.006, thick - 0.005, size[1] - 0.006), "paper", 0.001)
        for k in (0.0015, thick - 0.0015):
            box((0, k, 0), (size[0], 0.003, size[1]), hue, 0.001)
        box((-size[0] / 2 + 0.0015, thick / 2, 0), (0.003, thick, size[1]), hue, 0.001)
        if cover:
            lay(cover, size[0] - 0.002, size[1] - 0.002, 0, thick - 0.0006, 0, 0, 0, 1)
    return y + thick


def mug(skin, h=0.095, r=0.041):
    lathe([(0, r * 0.8), (0.004, r * 0.88), (0.02, r), (h - 0.003, r), (h, r - 0.0015), (h - 0.003, r - 0.004), (0.012, r - 0.006)], skin, 18, caps=True, out=False)
    lathe([(h * 0.8, r - 0.0045), (h * 0.801, 0.0)], "soil", 12, caps=False, out=False)
    tube(curve([(r - 0.002, h * 0.8, 0), (r + 0.024, h * 0.75, 0), (r + 0.026, h * 0.35, 0), (r - 0.002, h * 0.22, 0)], 4), 0.005, skin, 6)


# ---------------------------------------------------------------- plants
def plant_calathea(x, y, z, size, turn=0.0, pot="ceramic"):
    with at(x, y, z, turn, scale=size):
        lathe([(0, 0.11), (0.01, 0.125), (0.2, 0.16), (0.215, 0.162), (0.215, 0.15), (0.17, 0.145)], pot, 22, out=False)
        lathe([(0.18, 0.147), (0.185, 0.0)], "soil", 14, caps=False, out=False)
        with at(1.0, 0.16, 0):
            scan("calathea", "calathea_orbifolia_01", 2600, ("_a",), material="leaves")


def plant_tall(x, z, turn, tris, which, size=1.0, pot="terracotta", r=0.17, h=0.32):
    with at(x, 0, z, turn):
        lathe([(0, r * 0.72), (0.012, r * 0.78), (h - 0.05, r * 0.97), (h - 0.048, r * 1.06), (h, r * 1.07), (h, r * 0.95), (h - 0.05, r * 0.92)], pot, 26, out=False)
        lathe([(h - 0.045, r * 0.93), (h - 0.04, 0.0)], "soil", 16, caps=False, out=False)
        lathe([(0, r * 0.95), (0.02, r * 1.05), (0.022, r * 1.02), (0.008, r * 0.9)], pot, 22, out=False)
        place = {"d": 4.0, "c": 1.98, "a": -2.0}[which]
        with at(0, h - 0.05, 0, scale=size), at(-place, 0, 0):
            scan("pachira", "pachira_aquatica_01", tris, (f"leaves_{which}",), material="leaves", mats=("leaves",))
            scan("bark", "pachira_aquatica_01", 500, (f"bark_{which}",))


def tulip(x, z, h, skin, bend):
    a = DICE.uniform(0, 6.28)
    top = (x + bend * math.cos(a), h, z + bend * math.sin(a))
    tube(curve([(x * 0.3, 0.02, z * 0.3), (x * 0.7, h * 0.55, z * 0.7), top], 4), 0.0028, "stem", 5)
    q = Vector((bend * math.cos(a) * 0.6, 0.12, bend * math.sin(a) * 0.6)).normalized()
    lathe([(0, 0.004), (0.008, 0.016), (0.022, 0.021), (0.04, 0.018), (0.052, 0.012), (0.05, 0.007)], skin, 9, top, q, out=False)
    for k in range(2):
        b = a + 2.4 * k + 1
        d = Vector((math.cos(b), 0, math.sin(b)))
        p = [Vector((x * 0.5, h * 0.25, z * 0.5)) + d * (0.05 * t) + Vector((0, h * 0.5 * t - 0.05 * t * t, 0)) for t in (0, 0.4, 0.75, 1.0)]
        side = d.cross(Vector((0, 1, 0)))
        v = [c + side * s * wd for c, wd in zip(p, (0.006, 0.014, 0.011, 0.001)) for s in (-1, 1)]
        emit(v, [(2 * i + a0, 2 * i + b0, 2 * i + c0) for i in range(3) for a0, b0, c0 in ((0, 1, 3), (0, 3, 2))], "stem", material="leaves", out=False)


# ---------------------------------------------------------------- the desks
def seat_frame(agent):
    s = LAYOUT["seat"][agent]
    return at(*s["at"], s["turn"])


def desk(top="oak", legs="steel", w=1.56, shape="frame"):
    """From the seat: the sitter faces +z, the top runs from z = 0.28 to 1.02."""
    y = LAYOUT["work"]["desk"]
    with using(dens=2.6):
        box((0, y - 0.0145, 0.65), (w, 0.029, 0.74), top, 0.005)
    if shape == "frame":
        for k in (-1, 1):
            x = k * (w / 2 - 0.09)
            for z in (0.36, 0.94):
                box((x, (y - 0.03) / 2, z), (0.045, y - 0.03, 0.03), legs, 0.004)
            for yy in (0.02, y - 0.05):
                box((x, yy, 0.65), (0.043, 0.03, 0.59), legs, 0.004)
        box((0, y - 0.055, 0.9), (w - 0.2, 0.04, 0.025), legs, 0.004)
    elif shape == "trestle":
        for k in (-1, 1):
            x = k * (w / 2 - 0.2)
            for z in (0.36, 0.94):
                for q in (-1, 1):
                    tube([(x + q * 0.03, y - 0.04, z), (x + q * 0.17, 0.0, z)], 0.017, legs, 4)
            for yy, s in ((y - 0.05, 0.03), (0.22, 0.13)):
                for q in ((-1, 1) if yy < 0.5 else (0,)):
                    box((x + q * s, yy, 0.65), (0.035, 0.05, 0.64), legs, 0.004)
    else:                                                   # a pedestal of drawers on the left, a panel on the right
        with using(dens=1.6):
            box((w / 2 - 0.24, 0.37, 0.64), (0.42, 0.66, 0.66), top, 0.004)
            box((-w / 2 + 0.02, 0.355, 0.65), (0.03, 0.71, 0.68), top, 0.004)
            box((-0.12, 0.44, 0.95), (w - 0.5, 0.5, 0.02), top, 0.003)
    # a tray of cables under the back edge, one that falls to its socket in the floor
    box((0.2, y - 0.1, 0.86), (0.5, 0.05, 0.09), legs if shape == "frame" else "black", 0.004)
    box((0.67, 0.006, 1.09), (0.12, 0.012, 0.12), "steel", 0.003)
    tube(curve([(0.35, y - 0.1, 0.88), (0.42, 0.42, 0.93), (0.38, 0.12, 0.9), (0.45, 0.012, 1.0), (0.62, 0.008, 1.08)], 5), 0.0045, "black", 5)


def monitor(agent, x, z, stand="black", w=0.545, h=0.315, y=1.045, print_=None, spin=0.0):
    """Turned towards the sitter; the picture is a plane of its own, `screen.<agent>`."""
    top = LAYOUT["work"]["desk"]
    with at(x, 0, z, math.degrees(math.atan2(-x, -z)) + spin):
        with at(0, y, 0, 0, -4):
            box((0, 0, 0), (w + 0.016, h + 0.022, 0.02), "black", 0.004)
            box((0, -0.01, -0.02), (w * 0.62, h * 0.62, 0.03), "black", 0.012)
            box((0, 0, 0.0101), (w + 0.004, h + 0.004, 0.0006), "gloss", 0)
            with at(0, 0.002, 0.0112), using(node=f"screen.{agent}"):
                emit([(-w / 2, -h / 2, 0), (w / 2, -h / 2, 0), (w / 2, h / 2, 0), (-w / 2, h / 2, 0)], [(0, 1, 2), (0, 2, 3)], "gloss", np.array([[(0, 0), (1, 0), (1, 1)], [(0, 0), (1, 1), (0, 1)]], float), material="screen", out=False)
            if print_:
                with at(0.02, -0.01, -0.036, 180):
                    sheet(print_, 0.12, 0.09)
        box((0, (top + y) / 2, -0.045), (0.06, y - top + 0.04, 0.018), stand, 0.004, tilt=-3)
        box((0, top + 0.006, -0.035), (0.23, 0.011, 0.17), stand, 0.005)
        tube(curve([(0.03, y - 0.1, -0.04), (0.06, top + 0.1, -0.09), (0.02, top + 0.03, -0.14), (0.03, top - 0.06, -0.2)], 5), 0.0035, "black", 5)


def keyboard(print_="keys", w=0.43, d=0.142, y=0.745, x=0.0, z=0.44):
    body = "black" if print_ == "keys" else "pale"
    with at(x, y, z, DICE.uniform(-2, 2), 2.5), using(dens=2.4):
        box((0, 0.006, 0), (w, 0.012, d), body, 0.003)
        with at(0, 0.0128, 0, 180, -90):                    # read from the seat
            sheet(print_, w - 0.008, d - 0.008)
    cushion((x - 0.3, y + 0.012, z + 0.01), (0.062, 0.034, 0.105), body, 0.1, 5, 3.0, 0, turn=8)


def lamp(agent, x, z, aim, skin="steel", reach=0.26, y=None):
    """An arm lamp; what glows is a node of its own, `lamp.<agent>`."""
    y = LAYOUT["work"]["desk"] if y is None else y
    with at(x, y, z, aim):
        lathe([(0, 0.088), (0.014, 0.088), (0.022, 0.08), (0.025, 0.02), (0.05, 0.014)], skin, 24)
        a, b, c = Vector((0, 0.05, 0)), Vector((0, 0.36, -0.13)), Vector((0, 0.5, reach))
        for k in (-1, 1):
            o = Vector((k * 0.011, 0, 0))
            tube([a + o, b + o], 0.0042, skin, 6)
            tube([b + o, c + o], 0.0042, skin, 6)
        for p in (a, b, c):
            lathe([(-0.017, 0.012), (0.017, 0.012)], "zinc", 10, p, (1, 0, 0))
        tube([a + Vector((0, 0.05, -0.022)), a + Vector((0, 0.15, -0.056))], 0.006, "zinc", 6)
        tube(curve([a, (0.0, 0.2, -0.1), b, (0.0, 0.42, 0.06), c], 4), 0.0025, "black", 5)
        d = Vector((0, -1, 0.32)).normalized()
        lathe([(-0.05, 0.016), (-0.03, 0.026), (-0.005, 0.03), (0.005, 0.045), (0.095, 0.082), (0.097, 0.081), (0.008, 0.042)], skin, 24, c + d * 0.02, d, out=False)
        lathe([(0.0955, 0.0793), (0.009, 0.041)], "white", 24, c + d * 0.02, d, caps=False, out=False)
        with at(*(c + d * 0.02)), using(node=f"lamp.{agent}"):
            lathe([(0.0, 0.014), (0.02, 0.016), (0.035, 0.026), (0.052, 0.028), (0.066, 0.019), (0.071, 0.004)], "bulb", 14, (0, 0, 0), d)
        SPOTS[agent] = here() @ (c + d * 0.075), here().to_3x3() @ d


SPOTS: dict[str, tuple] = {}


def cup(x, z, skin, pens=5, y=None, reds=False):
    y = LAYOUT["work"]["desk"] if y is None else y
    with at(x, y, z):
        lathe([(0, 0.036), (0.098, 0.039), (0.1, 0.037), (0.006, 0.034)], skin, 24, out=False)
        for k in range(pens):
            a, t = DICE.uniform(0, 6.28), DICE.uniform(0.012, 0.026)
            p, q = Vector((-math.cos(a) * 0.022, 0.008, -math.sin(a) * 0.022)), Vector((math.cos(a) * t, 0.17 + DICE.uniform(-0.02, 0.02), math.sin(a) * t))
            hue = DICE.choice(["mail", "mail2", "mail"]) if reds else DICE.choice(["steel", "blue", "mail", "olive", "white", "tan"])
            tube([p, q], 0.0037, hue, 6)
            tube([q, q + (q - p).normalized() * 0.012], lambda t: 0.0036 * (1 - 0.85 * t), "tan", 6)


def pencil(x, y, z, turn, skin, n=0.175):
    with at(x, y + 0.004, z, turn):
        lathe([(0, 0.0038), (n - 0.02, 0.0038), (n, 0.0008)], skin, 6, (-n / 2, 0, 0), (1, 0, 0), 30)
        lathe([(n - 0.02, 0.0039), (n - 0.004, 0.0014)], "tan", 6, (-n / 2, 0, 0), (1, 0, 0), 30, caps=False)


def chair(agent):
    """Five castors, a gas column, a seat and a back that have been sat in. A node: `chair.<agent>`, origin on the floor under the seat."""
    y = LAYOUT["work"]["seat"]
    with seat_frame(agent), at(0, 0, -0.02), using(node=f"chair.{agent}", dens=1.6):
        with at(0, 0, 0, DICE.uniform(0, 72)):
            for k in range(5):
                with at(0, 0, 0, 72 * k):
                    loft([[(sx * w, yy + sy * h, z) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))] for z, yy, w, h in ((0.03, 0.105, 0.026, 0.02), (0.2, 0.09, 0.02, 0.013), (0.295, 0.078, 0.015, 0.009))], "black", crease=50)
                    with at(0, 0.03, 0.285, DICE.uniform(0, 360)):
                        for q in (-1, 1):
                            lathe([(-0.009, 0.022), (-0.007, 0.03), (0.007, 0.03), (0.009, 0.022)], "rubber", 12, (q * 0.016, 0, 0.012), (1, 0, 0))
                        tube([(0, 0.02, 0), (0, 0.05, 0)], 0.007, "zinc", 6)
        lathe([(0.08, 0.034), (0.13, 0.034), (0.2, 0.027), (0.3, 0.027)], "black", 14)
        lathe([(0.29, 0.016), (y - 0.08, 0.016)], "chrome", 12)
        box((0, y - 0.075, -0.01), (0.2, 0.03, 0.26), "black", 0.008)
        tube([(0.1, y - 0.075, 0.04), (0.2, y - 0.075, 0.05), (0.235, y - 0.07, 0.05)], 0.005, "black", 6)
        soft = lambda px, py, pz: (px, py - 0.03 * max(0.0, pz - 0.15) / 0.1 - 0.012 * math.exp(-((px / 0.13) ** 2 + ((pz + 0.03) / 0.13) ** 2)), pz)
        with at(0, y - 0.03, -0.005):
            cushion((0, 0, 0), (0.49, 0.075, 0.48), "slate", 0.12, 9, 5, 0.004, 3, shape=soft)
        bend = lambda px, py, pz: (px, py, pz + 0.03 + 0.6 * px * px - 0.07 * math.exp(-((py + 0.12) / 0.16) ** 2) * 0.6)
        with at(0, y + 0.36, -0.265, 0, -8):
            cushion((0, 0, 0), (0.45, 0.52, 0.06), "slate", 0.1, 9, 5, 0.004, 4, shape=bend)
        tube(curve([(0, y - 0.08, -0.12), (0, y - 0.09, -0.24), (0, y + 0.02, -0.315), (0, y + 0.3, -0.31)], 5), 0.02, "black", 8)
        for k in (-1, 1):
            tube(curve([(k * 0.12, y - 0.075, -0.04), (k * 0.275, y - 0.07, -0.04), (k * 0.29, y + 0.05, -0.05), (k * 0.285, y + 0.175, -0.05)], 4), 0.012, "black", 7)
            box((k * 0.285, y + 0.19, -0.03), (0.07, 0.028, 0.24), "black", 0.012)


def lotte():
    y = LAYOUT["work"]["desk"]
    with seat_frame("lotte"):
        desk("pale oak", "white")
        monitor("lotte", -0.46, 0.76, "white", print_="photo2")
        keyboard("keys2", 0.3, 0.112)
        lamp("lotte", -0.7, 0.42, 60, "rust", 0.22)
        with at(0.6, y, 0.82, 20):                          # tulips
            vase([(0, 0.045), (0.008, 0.052), (0.07, 0.062), (0.14, 0.05), (0.19, 0.036), (0.215, 0.044), (0.216, 0.042), (0.19, 0.032), (0.15, 0.042)], "ceramic")
            with at(0, 0.12, 0):
                for k in range(11):
                    a, q = k * 2.4, 0.02 + 0.011 * k ** 0.9
                    tulip(q * math.cos(a), q * math.sin(a), 0.24 + DICE.uniform(-0.05, 0.04) - q * 0.4, ["rose", "pink", "white", "lilac", "rose"][k % 5], 0.02 + 0.03 * DICE.random())
        with at(0.18, y, 0.86, -8):                         # the letters, standing in their rack
            box((0, 0.006, 0), (0.27, 0.012, 0.15), "oak", 0.003)
            for k in range(4):
                box((0, 0.06, -0.066 + 0.044 * k), (0.27, 0.11, 0.006), "oak", 0.002)
            r = random.Random(3)
            for k in range(3):
                for j in range(3):
                    with at(r.uniform(-0.03, 0.03), 0.085 + r.uniform(-0.01, 0.022), -0.044 + 0.044 * k + 0.009 * (j - 1), r.uniform(-2, 2), r.uniform(-6, 6), r.uniform(-3, 3)):
                        sheet(r.choice(["envelope", "envelope2"]), 0.215, 0.14)
                        with at(0, 0, -0.0012, 180):
                            sheet("envelope", 0.215, 0.14, part=(0.02, 0.62, 0.3, 0.95))
        lay("envelope", 0.22, 0.145, 0.42, y, 0.36, 170, 0.003)
        lay("envelope2", 0.22, 0.145, 0.52, y + 0.0015, 0.45, 152, 0.003)
        lay("hand", 0.21, 0.297, -0.2, y, 0.72, 196)
        with at(0.33, y, 0.62, 30):
            mug("rose")
        with at(-0.12, y, 0.9, -60):
            mug("teal")
        cup(-0.05, 0.97, "sage", 6)
        with at(0.72, y, 0.5):
            scan("jug", "jug_01", 900)
        anchor("perch.lotte", -0.46, 1.215, 0.76, 0)
    chair("lotte")


def bram():
    y = LAYOUT["work"]["desk"]
    with seat_frame("bram"):
        desk("smoked", "oak", shape="trestle")
        monitor("bram", -0.45, 0.78)
        keyboard(x=-0.048)                                  # the letter lies on its right
        lamp("bram", 0.72, 0.86, 215, "green", 0.24)
        with at(0.42, y, 0.8, 16):                          # its face to the room: he is proud of it
            scan("radio", "vintage_radio_transceiver", 9000, ("vintage_radio_transceiver",), skip=("antenna", "cable", "micro", "morse", "speaker", "dial"))
            scan("radio2", "vintage_radio_transceiver", 1500, ("dial", "speaker"), skip=("plug",))
        with at(0.62, y, 0.5, 190):
            scan("meter", "retro_multimeter", 1500, skip=("cables",))
        with at(0.12, y, 0.9, 24):                          # a node on the bench: a board, its antenna
            box((0, 0.008, 0), (0.05, 0.016, 0.1), "green", 0.002)
            box((0, 0.018, 0.012), (0.034, 0.006, 0.04), "gloss", 0.001)
            tube([(0.014, 0.012, -0.05), (0.014, 0.03, -0.055), (0.014, 0.16, -0.056)], 0.0045, "black", 7)
        lay("chart", 0.21, 0.27, 0.25, y, 0.62, 176)
        lay("text2", 0.21, 0.297, -0.12, y, 0.72, 160)
        with at(-0.22, y, 0.66, 80):
            mug("steel")
        tube(curve([(0.5, y + 0.05, 0.86), (0.36, y + 0.01, 0.97), (0.1, y + 0.006, 0.98), (0.02, y + 0.005, 0.86), (0.1, y + 0.012, 0.84)], 6), 0.003, "black", 5)
        pencil(0.03, y, 0.62, 30, "olive")
        anchor("perch.bram", -0.45, 1.215, 0.78, 0)
    chair("bram")
    # his bench under the window: what a radio man never puts away
    with at(-1.62, 0, Z0 + 0.03), using(dens=1.5):
        w, d, h = 1.3, 0.4, 0.72
        box((0, h - 0.015, d / 2), (w, 0.03, d), "oak", 0.004)
        for i in (-1, 1):
            for z in (0.04, d - 0.04):
                box((i * (w / 2 - 0.03), h / 2 - 0.015, z), (0.035, h - 0.03, 0.035), "steel", 0.003)
        box((0, 0.2, d / 2), (w - 0.06, 0.02, d - 0.04), "oak", 0.003)
        with at(-0.36, h, 0.23, 6):
            box((0, 0.105, 0), (0.33, 0.21, 0.3), "pale", 0.008)
            with at(0, 0.105, 0.1512):
                sheet("scope", 0.32, 0.2)
            for k in (-1, 1):
                box((k * 0.174, 0.13, 0.02), (0.014, 0.05, 0.16), "black", 0.004)
        with at(0.08, h, 0.22, -4):
            box((0, 0.055, 0), (0.44, 0.1, 0.27), "steel", 0.004)
            with at(0, 0.055, 0.1362):
                sheet("rack", 0.43, 0.098)
            box((0.01, 0.135, -0.02), (0.36, 0.055, 0.22), "dark", 0.004)
            with at(0.01, 0.135, 0.0912):
                sheet("rack", 0.35, 0.053, part=(0.35, 0, 1, 1))
        for k in range(4):                                  # a coil of coaxial cable
            ring = [(0.47 + (0.1 + 0.006 * k) * math.cos(a), h + 0.012 + 0.011 * k, 0.2 + (0.1 + 0.004 * k) * math.sin(a)) for a in (i * math.pi / 9 for i in range(18))]
            tube(ring + ring[:1], 0.0055, "black", 5, caps=False)
        with at(-0.34, 0.21, 0.2, 5):
            scan("box", "cardboard_box_01", 900)
        with at(0.2, 0.21, 0.2):
            books(-0.18, 0.36, 0, 0.1, 5, (0.2, 0.27), 0.17)
    # antennas against the wall: two collinears in glass fibre, a small yagi
    for x, h, lean in ((-0.86, 1.72, 2.5), (-0.79, 1.35, 3.6)):
        with at(x, 0, Z0 + 0.17, 0, -4.5, lean):
            lathe([(0, 0.016), (0.16, 0.016), (0.165, 0.021), (0.2, 0.021), (0.205, 0.011), (h - 0.02, 0.0095), (h, 0.004)], "ceramic", 10)
            lathe([(0.0, 0.0165), (0.165, 0.0165)], "zinc", 10)


def ines():
    y = LAYOUT["work"]["desk"]
    with seat_frame("ines"):
        desk("oak", "white")
        keyboard("keys2", 0.3, 0.112)
        # her laptop on a stand: the lid and its stickers face the room
        with at(-0.43, 0, 0.74, math.degrees(math.atan2(0.43, -0.74))):
            for k in (-1, 1):
                extrude_side(k * 0.1, [(0.07, y), (0.1, y), (0.025, y + 0.108), (-0.13, y + 0.135), (-0.13, y + 0.12), (0.005, y + 0.092)], 0.014, "white")
            with at(0, y + 0.128, -0.02, 0, 11):
                box((0, 0, 0), (0.325, 0.013, 0.225), "zinc", 0.005)
                with at(0, 0.0072, -0.02, 0, -90):
                    sheet("keys", 0.27, 0.1)
                with at(0, 0.006, -0.112, 0, -19):
                    box((0, 0.11, 0), (0.325, 0.218, 0.007), "zinc", 0.003)
                    box((0, 0.11, 0.0036), (0.319, 0.212, 0.0006), "gloss", 0)
                    with at(0, 0.112, 0.0046), using(node="screen.ines"):
                        emit([(-0.152, -0.096, 0), (0.152, -0.096, 0), (0.152, 0.096, 0), (-0.152, 0.096, 0)], [(0, 1, 2), (0, 2, 3)], "gloss", np.array([[(0, 0), (1, 0), (1, 1)], [(0, 0), (1, 1), (0, 1)]], float), material="screen", out=False)
                    with at(0, 0.11, -0.0042, 180), using(dens=2.5):
                        sheet("lid", 0.316, 0.21)
        lamp("ines", 0.72, 0.9, 205, "white", 0.24)
        # a tablet and phones on their stands, a sketchbook, another phone lying about
        with at(0.42, y, 0.86, 205):
            box((0, 0.045, 0.02), (0.08, 0.012, 0.09), "zinc", 0.003, tilt=60)
            with at(0, 0.105, 0.0, 0, -22):
                box((0, 0, 0), (0.25, 0.178, 0.007), "steel", 0.003)
                with at(0, 0, 0.004):
                    sheet("tablet", 0.24, 0.168)
        for x, z, t in ((0.2, 0.93, 208), (0.06, 0.9, 162)):
            with at(x, y, z, t):
                box((0, 0.01, 0.008), (0.06, 0.018, 0.05), "black", 0.004)
                with at(0, 0.088, 0, 0, -16):
                    box((0, 0, 0), (0.074, 0.152, 0.008), "black", 0.003)
                    with at(0, 0, 0.0046):
                        sheet("phone", 0.069, 0.146)
        lay("sketch1", 0.29, 0.205, 0.46, y + 0.006, 0.55, 187, 0.004)
        box((0.46, y + 0.003, 0.55), (0.3, 0.006, 0.21), "black", 0.001, 187)
        pencil(0.5, y + 0.008, 0.5, 40, "teal")
        pencil(0.7, y, 0.6, 75, "rust")
        for k, (x, z, t) in enumerate(((-0.1, 0.72, 12), (-0.03, 0.78, -9), (-0.7, 0.42, 20))):
            lay("notes", 0.076, 0.076, x, y, z, 180 + t, 0.006, part=(0.25 * k, 0.333 * (k % 3), 0.25 * k + 0.25, 0.333 * (k % 3) + 0.333))
        with at(-0.2, y, 0.95, 120):
            mug("pink")
        h = book_flat(-0.66, y, 0.55, 80, "teal", 0.022, cover="book3")
        with at(-0.66, h, 0.55, 20):
            box((0, 0.004, 0), (0.074, 0.008, 0.152), "black", 0.003)
        # her backpack on the floor
        with at(-0.98, 0, 0.82, 35):
            def sack(w, d, h, z, seed):
                rows = []
                for q, kw, kd, back in ((0.0, 0.8, 0.7, 0), (0.03, 0.97, 0.94, 0), (0.12, 1.02, 1.08, 0), (0.35, 1.0, 1.1, 0), (0.62, 0.95, 0.98, 0.1), (0.82, 0.86, 0.8, 0.22), (0.94, 0.68, 0.55, 0.3), (0.99, 0.4, 0.28, 0.34), (1.0, 0.05, 0.05, 0.34)):
                    ring = []
                    for k in range(32):
                        t = -2 * math.pi * k / 32
                        c, n = math.cos(t), math.sin(t)
                        fold = 1 + 0.025 * math.sin(3 * t + 9 * q + seed) + 0.018 * math.sin(7 * t - 14 * q + seed)
                        ring.append((w * kw * fold * math.copysign(abs(c) ** 0.55, c), h * q, z + d * (kd * fold * math.copysign(abs(n) ** 0.55, n) - back)))
                    rows.append(ring)
                loft(rows, "moss", crease=70)
            sack(0.15, 0.085, 0.44, 0, 1)
            sack(0.115, 0.05, 0.21, 0.098, 4)
            for w, h, z in ((0.1, 0.165, 0.147), (0.125, 0.34, 0.086)):      # zips
                tube(curve([(-w, h - 0.05, z - 0.02), (-w * 0.75, h - 0.004, z - 0.002), (0, h + 0.006, z + 0.002), (w * 0.75, h - 0.004, z - 0.002), (w, h - 0.05, z - 0.02)], 4), 0.004, "char", 6)
            tube(curve([(-0.035, 0.425, -0.03), (-0.02, 0.465, -0.035), (0.02, 0.465, -0.035), (0.035, 0.425, -0.03)], 4), 0.007, "char", 6)
        anchor("perch.ines", 0.03, y + 0.002, 0.62 + 0.36, 0)
    chair("ines")


def extrude_side(x, shape, depth, skin):
    """An outline given as (z, y), `depth` thick along x."""
    with at(x, 0, 0, 90):
        extrude([(-z, yy) for z, yy in shape], depth, skin)


def victor():
    y = LAYOUT["work"]["desk"]
    with seat_frame("victor"):
        desk("walnut", "walnut", shape="solid")
        monitor("victor", 0.5, 0.78)
        keyboard(x=-0.048)
        lamp("victor", -0.68, 0.88, 150, "brass", 0.24)
        lay("form", 0.21, 0.297, -0.42, y, 0.5, 180, 0.0015)
        pile(-0.42, y, 0.84, 180, 0.03, "text3", loose=1, mess=0.4)
        with at(-0.16, y, 0.93, 0):                         # law books between two weights, and one on its side
            for k in range(5):
                scan("lawbooks", "book_encyclopedia_set_01", 260, (f"book{k + 1:02d}",), mats=("cover",), move=lambda name, v, k=k: v - [0.16, 0, 0.09])
            for s in (-0.185, -0.03):
                box((s, 0.05, 0.0), (0.012, 0.1, 0.1), "brass", 0.002)
        for k, s in enumerate(("steel", "mail", "steel")):
            pencil(-0.24 + 0.0, y, 0.56 + 0.02 * k, 0, s)
        with at(0.2, y, 0.72):
            mug("white")
        padlock(0.02, y + 0.0, 0.8, 0.9, lying=True)
        anchor("perch.victor", 0.5, 1.215, 0.78, 0)
    chair("victor")
    with at(3.02, 0, Z0 + 0.36, -2), using(dens=1.5):       # the filing cabinet and its padlock
        box((0, 0.66, 0), (0.47, 1.3, 0.6), "sage", 0.006)
        box((0, 0.012, 0), (0.45, 0.024, 0.57), "black", 0)
        for k in range(4):
            yy = 0.185 + 0.318 * k
            box((0, yy, 0.303), (0.435, 0.3, 0.018), "sage", 0.005)
            box((0, yy + 0.05, 0.316), (0.11, 0.045, 0.004), "zinc", 0.001)
            with at(0, yy + 0.05, 0.3192):
                sheet("tag", 0.095, 0.034)
            tube(curve([(-0.06, yy - 0.02, 0.312), (-0.055, yy - 0.024, 0.337), (0.055, yy - 0.024, 0.337), (0.06, yy - 0.02, 0.312)], 3), 0.005, "zinc", 6)
        for k in (1.135, 0.5):                              # a steel bar over the drawers, locked
            box((0.19, k, 0.32), (0.04, 0.03, 0.02), "zinc", 0.003)
        box((0.19, 0.7, 0.326), (0.024, 1.18, 0.006), "zinc", 0.002)
        padlock(0.19, 1.13, 0.345, 1.0)
        with at(-0.06, 1.31, -0.05, 4):
            for k in range(6):
                scan("lawbooks", "book_encyclopedia_set_01", 260, (f"book{k + 6:02d}",), mats=("cover",), move=lambda name, v, k=k: v - [0.22, 0, -0.03])
        with at(0.13, 1.31, 0.12, -10):
            scan("clipboard", "clipboard", 500)


def padlock(x, y, z, size, lying=False):
    with at(x, y + (0.012 if lying else 0), z, 25 if lying else 0, -90 if lying else 0, scale=size):
        box((0, -0.03, 0), (0.05, 0.044, 0.02), "brass", 0.006)
        tube(curve([(-0.016, -0.01, 0), (-0.016, 0.014, 0), (0, 0.03, 0), (0.016, 0.014, 0), (0.016, -0.01, 0)], 4), 0.004, "chrome", 7)
        lathe([(0, 0.006), (0.002, 0.005)], "black", 8, (0, -0.032, 0.01), (0, 0, 1))


def nora():
    y = LAYOUT["work"]["desk"]
    with seat_frame("nora"):
        desk("oak", "steel")
        monitor("nora", 0.5, 0.78, "zinc")
        keyboard(x=-0.048)
        lamp("nora", 0.73, 0.45, 285, "navy", 0.2)
        pile(-0.55, y, 0.8, 176, 0.125, "proof1", loose=4, mess=6)
        pile(-0.27, y, 0.86, 184, 0.052, "proof2", loose=3, mess=6)
        lay("proof2", 0.21, 0.297, 0.3, y, 0.44, 176, 0.003)
        lay("proof1", 0.21, 0.297, -0.52, y, 0.47, 200, 0.004)
        pencil(0.24, y + 0.004, 0.5, 65, "mail")
        pencil(-0.5, y + 0.006, 0.46, 120, "mail")
        cup(0.13, 0.95, "white", 6, reds=True)
        with at(0.02, y, 0.8, 178):                         # the dictionary, open
            for s in (-1, 1):
                loft([[(s * px, py, pz) for px, py in ((0.0, 0.004), (0.0, 0.034), (0.03, 0.045), (0.09, 0.041), (0.152, 0.024), (0.156, 0.004))] for pz in (-0.115, 0.115)], "paper", crease=50)
                box((s * 0.082, 0.002, 0), (0.166, 0.004, 0.24), "wine", 0.001)
                v = [(s * px, py + 0.001, pz) for pz in (-0.11, 0.11) for px, py in ((0.002, 0.034), (0.03, 0.045), (0.09, 0.041), (0.15, 0.024))]
                t = [q for i in range(3) for q in ((i, i + 4, i + 5), (i, i + 5, i + 1))]
                uv = [[((i % 4) / 3 if s > 0 else 1 - (i % 4) / 3, 1 - i // 4) for i in q] for q in t]
                emit(v, [q[::s] for q in t], "paper", cell_uv("text1", np.array(uv, float)[:, ::s]), crease=80, out=False)
        with at(-0.24, y + 0.066, 0.84, 30, -88):
            scan("glass", "magnifying_glass_01", 700, mats=("glass_01",))
        with at(-0.74, y, 0.5, 0):
            mug("wine")
        with at(-0.1, y, 0.95, 100):
            scan("stapler", "vintage_stapler", 700, skip=("staple_single", "staples"))
        anchor("perch.nora", 0.5, 1.215, 0.78, 0)
    chair("nora")


# ---------------------------------------------------------------- the rest of the room
def perch():
    x, y, z = LAYOUT["spots"]["perch"]["at"]
    with at(x, 0, z), using(dens=1.5):
        lathe([(0, 0.17), (0.02, 0.175), (0.03, 0.165), (0.034, 0.05)], "oak", 26)
        tube([(0, 0.03, 0), (0.002, 0.8, 0), (0, y - 0.02, 0)], lambda t: 0.017 - 0.004 * t, "oak", 10)
        tube(curve([(-0.24, y - 0.012, 0.004), (-0.1, y - 0.004, -0.004), (0.02, y - 0.012, 0.003), (0.14, y - 0.008, 0.0), (0.25, y + 0.004, -0.006)], 4), lambda t: 0.0115 + 0.0025 * math.sin(9 * t), "smoked", 8)
        tube(curve([(0.12, y - 0.01, 0), (0.17, y + 0.05, 0.02), (0.2, y + 0.13, 0.03)], 4), lambda t: 0.007 * (1 - 0.6 * t), "smoked", 6)
        for k in (-1, 1):
            lathe([(0, 0.02), (0.025, 0.03), (0.027, 0.028), (0.005, 0.016)], "copper", 14, (k * 0.2, y + 0.004, 0.03), out=False)
        lathe([(0, 0.13), (0.008, 0.14), (0.02, 0.145), (0.02, 0.14), (0.008, 0.13)], "zinc", 22, (0, 0.62, 0), out=False)
        anchor("perch", 0, y, 0, LAYOUT["spots"]["perch"]["turn"])


def clock():
    with at(LAYOUT["clock"][0], LAYOUT["clock"][1], Z0 + 0.004), using(dens=2.0):
        r = 0.165
        lathe([(0, r + 0.004), (0.03, r + 0.006), (0.042, r), (0.042, r - 0.012), (0.026, r - 0.014)], "steel", 40, axis=(0, 0, 1), out=False)
        n = 40
        ring = [(r * 0.94 * math.cos(2 * math.pi * k / n), r * 0.94 * math.sin(2 * math.pi * k / n)) for k in range(n)]
        t = [(0, k, k + 1) for k in range(1, n - 1)]
        emit([(px, py, 0.027) for px, py in ring], t, "white", cell_uv("clock", np.array([[(ring[i][0] / r / 1.88 + 0.5, ring[i][1] / r / 1.88 + 0.5) for i in q] for q in t])), out=False)
        for name, n0, w, z in (("clock.hour", 0.088, 0.011, 0.031), ("clock.minute", 0.132, 0.0075, 0.034)):
            with at(0, 0, z), using(node=name):              # pointing at twelve; the scene turns them about z
                box((0, n0 / 2 - 0.012, 0), (w, n0 + 0.024, 0.002), "black", 0)
                if name == "clock.minute":
                    lathe([(0, 0.01), (0.003, 0.009)], "black", 12, axis=(0, 0, 1))


def pendants():
    """Enamelled shades over the desks; their bulbs are one node, `lamp.room`."""
    bulbs = []
    for agent, (dx, dz, y) in LAYOUT["pendants"].items():
        with seat_frame(agent):
            p = here() @ Vector((dx, 0, dz))
        with at(p.x, y, p.z, DICE.uniform(0, 90)):
            lathe([(0.0, 0.185), (0.004, 0.187), (0.035, 0.165), (0.075, 0.11), (0.1, 0.05), (0.125, 0.032), (0.17, 0.028), (0.18, 0.02), (0.182, 0.001)], "green", 32, caps=False)
            lathe([(0.099, 0.0), (0.097, 0.048), (0.073, 0.107), (0.034, 0.162), (0.002, 0.183)], "white", 32, caps=False, out=False)    # from the top down: it faces inwards
            tube([(0, 0.17, 0), (0, TOP - y - 0.03, 0)], 0.0035, "black", 5)
            lathe([(0, 0.045), (0.03, 0.05)], "black", 16, (0, TOP - y - 0.03, 0))
            SPOTS[f"room.{agent}"] = here() @ Vector((0, 0.004, 0)), Vector((0, -1, 0))
            bulbs.append(here().copy())
    with using(node="lamp.room"):
        PIVOTS["lamp.room"] = Matrix()
        for m in bulbs:
            STACK.append(m)
            vase([(-0.042, 0.002), (-0.036, 0.02), (-0.018, 0.04), (0.004, 0.046), (0.028, 0.038), (0.05, 0.02), (0.095, 0.014)], "bulb", 20, 2)     # an opal globe: it shows under the rim
            STACK.pop()


def lounge():
    """The corner under the second window: a sofa, a rug, a low table."""
    with at(4.02, 0, Z0 + 0.52, -3), using(dens=1.4):
        w, d = 1.62, 0.84
        cushion((0, 0.21, 0), (w - 0.04, 0.2, d - 0.06), "moss", 0.0, 8, 12, 0.003, 1)
        for k in (-1, 1):
            cushion((k * (w - 0.42) / 4, 0.375, 0.05), ((w - 0.42) / 2 + 0.01, 0.17, d - 0.2), "moss", 0.22, 10, 6, 0.008, 2 + k)
            cushion((k * (w - 0.42) / 4, 0.62, -0.24), ((w - 0.44) / 2, 0.42, 0.18), "moss", 0.35, 10, 5, 0.012, 7 + k, tilt=-12, turn=k * -2)
            cushion((k * (w / 2 - 0.1), 0.36, 0.0), (0.2, 0.5, d - 0.02), "moss", 0.12, 8, 7, 0.006, 11 + k)
            for z in (-0.33, 0.33):
                tube([(k * 0.68, 0.12, z), (k * 0.7, 0.0, z * 1.05)], lambda t: 0.021 - 0.008 * t, "walnut", 8)
        cushion((0, 0.45, -0.36), (w - 0.06, 0.62, 0.14), "moss", 0.05, 8, 9, 0.004, 14, tilt=-6)
        with at(-0.42, 0.6, 0.08, 24, 62):
            scan("pillow", "throw_pillows_01", 900, ("pillow01",), move=lambda n, v: v - v.mean(0))
        throw(0.52, w, d)
    with using(dens=1.3), at(3.72, 0.004, -2.0, 4):
        with at(0, 0.0062, 0, 0, -90):
            sheet("rug", 2.05, 1.4, 0.0, n=4)
        box((0, 0.0, 0), (2.07, 0.0095, 1.42), "wool", 0.003)
    with at(3.62, 0.008, -2.02), using(dens=1.8):
        lathe([(0.36, 0.29), (0.365, 0.3), (0.385, 0.3), (0.39, 0.292)], "walnut", 36)
        for k in range(3):
            a = math.radians(120 * k + 20)
            tube([(0.17 * math.cos(a), 0.36, 0.17 * math.sin(a)), (0.25 * math.cos(a), 0.0, 0.25 * math.sin(a))], lambda t: 0.016 - 0.005 * t, "walnut", 8)
        top = 0.39
        h = book_flat(-0.08, top, 0.02, 25, "navy", 0.026, cover="book1")
        h = book_flat(-0.075, h, 0.025, 8, "rust", 0.02, (0.14, 0.2))
        with at(0.12, top, -0.07, 40):
            mug("ceramic")
        with at(0.1, top, 0.13):
            lathe([(0, 0.035), (0.03, 0.075), (0.032, 0.073), (0.008, 0.03)], "terracotta", 20, out=False)
    # a reading lamp behind the sofa's end
    with at(4.78, 0, -2.5), using(dens=1.2):
        lathe([(0, 0.13), (0.018, 0.13), (0.022, 0.03)], "black", 24)
        tube([(0, 0.02, 0), (0, 1.42, 0)], 0.009, "black", 8)
        lathe([(1.36, 0.19), (1.62, 0.13)], "linen", 28, caps=False)
        lathe([(1.619, 0.127), (1.361, 0.187)], "white", 28, caps=False, out=False)
        SPOTS["floor"] = here() @ Vector((0, 1.48, 0)), Vector((0, -1, 0))


def throw(x, w, d):
    """A blanket over the arm of the sofa."""
    n, m = 9, 26
    path = curve([(w / 2 - 0.36, 0.475, 0), (w / 2 - 0.23, 0.53, 0), (w / 2 - 0.19, 0.64, 0), (w / 2 - 0.1, 0.652, 0), (w / 2 + 0.005, 0.62, 0), (w / 2 + 0.028, 0.45, 0), (w / 2 + 0.03, 0.22, 0)], 4)[: m]
    m = len(path)
    v = []
    for i, p in enumerate(path):
        for j in range(n):
            q = j / (n - 1)
            fold = 0.007 * math.sin(q * 21 + i * 0.25) * min(1, i / 4)
            v.append((p.x + fold, p.y + abs(fold) * 0.8 + 0.006, 0.02 + (q - 0.5) * (0.46 + 0.02 * math.sin(i * 0.7)) + 0.03 * i / m))
    t = [q for i in range(m - 1) for j in range(n - 1) for q in ((i * n + j, i * n + j + 1, (i + 1) * n + j + 1), (i * n + j, (i + 1) * n + j + 1, (i + 1) * n + j))]
    emit(v, t, "clay", out=False, crease=80)


def shelves():
    """Against the right wall: steel uprights, oak boards, five years of a small company."""
    with at(X1 - 0.19, 0, 0.35, -90), using(dens=1.3):
        w, d, h = 1.7, 0.32, 2.15
        for x in (-w / 2, 0.0, w / 2):
            for z in (-d / 2 + 0.02, d / 2 - 0.02):
                box((x, h / 2, z), (0.028, h, 0.028), "steel", 0.003)
        levels = (0.12, 0.52, 0.92, 1.32, 1.72, 2.12)
        for y in levels:
            box((0, y, 0), (w + 0.03, 0.026, d), "oak", 0.003)
        up = 0.013
        books(-0.8, -0.1, levels[4] + up, 0.08, 1)
        books(0.05, 0.5, levels[3] + up, 0.08, 2)
        books(-0.8, -0.42, levels[2] + up, 0.07, 3)
        binders(0.05, 6, levels[2] + up)
        binders(-0.8, 8, levels[3] + up)
        for x, y, t in ((0.4, levels[1], 4), (-0.45, levels[0], -3)):
            with at(x, y + up, 0.0, t):
                scan("box", "cardboard_box_01", 900)
        with at(-0.45, levels[1] + up, 0.0, 3):               # rolled plans in a felt bin
            ring = lambda y, w, d: [(w * math.copysign(abs(math.cos(a)) ** 0.35, math.cos(a)), y + 0.004 * math.sin(3 * a), d * math.copysign(abs(math.sin(a)) ** 0.35, math.sin(a))) for a in (-2 * math.pi * k / 32 for k in range(32))]
            loft([ring(0, 0.18, 0.12), ring(0.1, 0.19, 0.127), ring(0.21, 0.193, 0.13), ring(0.213, 0.186, 0.123), ring(0.02, 0.175, 0.115)], "char", out=False)
            for k in range(6):
                x, z, q = DICE.uniform(-0.12, 0.12), DICE.uniform(-0.06, 0.06), DICE.uniform(0.27, 0.36)
                tube([(x * 0.6, 0.03, z * 0.5), (x * 1.15, q, z)], DICE.uniform(0.014, 0.021), "paper", 14)
        with at(0.62, levels[3] + up, 0.0, -15):
            frame("photo3", 0.13, 0.17, "black", True)
        plant_calathea(0.42, levels[4] + up, 0.0, 0.62, 70, "sage")
        with at(-0.18, levels[2] + up, 0.02, 30):
            vase([(0, 0.05), (0.01, 0.06), (0.08, 0.075), (0.15, 0.05), (0.2, 0.03), (0.22, 0.035), (0.219, 0.031)], "teal")
        pile(0.42, levels[0] + up, 0.0, 88, 0.1, "text2", mess=8)


def binders(x, n, y):
    for k in range(n):
        q = [0, 3, 1, 2, 5, 3, 0, 4, 6][k % 9]
        with at(x + 0.062 * k, y, 0.13 + DICE.uniform(-0.01, 0.006)):
            with at(0.03, 0.155, 0):
                sheet("binders", 0.058, 0.31, part=(q / 7, 0, (q + 1) / 7, 1))
            box((0.03, 0.155, -0.137), (0.058, 0.31, 0.272), {0: "dark", 1: "navy", 2: "white", 3: "dark", 4: "wine", 5: "grey", 6: "green"}[q], 0)


def board():
    """Left wall, near Lotte: a pin board, a low bench with parcels."""
    with at(X0 + 0.012, 1.55, 0.35, 90), using(dens=1.5):
        w, h = 1.3, 0.85
        box((0, 0, 0.006), (w, h, 0.012), "cork", 0)
        for y in (-1, 1):
            box((0, y * h / 2, 0.012), (w + 0.04, 0.03, 0.026), "oak", 0.003)
        for x in (-1, 1):
            box((x * w / 2, 0, 0.012), (0.03, h, 0.026), "oak", 0.003)
        r = random.Random(4)
        for name, sw, sh, x, y in (("calendar", 0.2, 0.24, -0.5, 0.22), ("text1", 0.17, 0.24, -0.24, 0.2), ("photo1", 0.14, 0.105, -0.02, 0.28), ("photo2", 0.14, 0.105, 0.0, 0.12), ("chart", 0.17, 0.22, 0.24, 0.2),
                                   ("sketch2", 0.24, 0.17, 0.47, 0.24), ("hand", 0.17, 0.24, -0.46, -0.2), ("photo3", 0.1, 0.13, -0.24, -0.16), ("envelope", 0.2, 0.13, 0.2, -0.13), ("form", 0.17, 0.24, 0.48, -0.17)):
            with at(x + r.uniform(-0.015, 0.015), y, 0.0135, 0, 0, r.uniform(-5, 5)):
                sheet(name, sw, sh, 0.006, n=2)
                lathe([(0, 0.004), (0.008, 0.0055), (0.011, 0.002)], r.choice(["mail", "teal", "white", "navy"]), 7, (0, sh / 2 - 0.015, 0.003), (0, 0, 1))
        for k in range(6):
            with at(-0.08 + 0.09 * (k % 4) + 0.02 * k, -0.27 - 0.07 * (k // 4), 0.0135, 0, 0, r.uniform(-8, 8)):
                sheet("notes", 0.076, 0.076, 0.008, (0.25 * (k % 4), 0.333 * (k % 3), 0.25 * (k % 4) + 0.25, 0.333 * (k % 3) + 0.333), 2)
    with at(X0 + 0.24, 0, 0.4, 90), using(dens=1.2):
        box((0, 0.43, 0), (1.3, 0.035, 0.36), "oak", 0.005)
        for x in (-0.56, 0.56):
            box((x, 0.207, 0), (0.035, 0.414, 0.32), "oak", 0.004)
        for x, z, t in ((-0.32, 0.0, 6), (0.36, 0.01, -9)):
            with at(x, 0.448, z, t):
                scan("box", "cardboard_box_01", 900)
        box((0.02, 0.475, 0.0), (0.24, 0.055, 0.17), "kraft", 0.003, 18)


def coats():
    """What people leave by the door: a rail, two coats, a scarf, an umbrella."""
    with at(X0 + 0.012, 1.68, -0.72, 90), using(dens=1.3):
        box((0.02, 0, 0), (0.64, 0.09, 0.022), "oak", 0.004)
        hooks = (-0.2, 0.03, 0.17, 0.27)
        for x in hooks:
            tube(curve([(x, 0.02, 0.01), (x, 0.025, 0.05), (x, 0.05, 0.065)], 3), 0.005, "black", 7)
            tube(curve([(x, -0.02, 0.01), (x, -0.045, 0.03), (x, -0.03, 0.05)], 3), 0.005, "black", 7)

        def hung(x, skin, long, wide, seed):
            """Cloth that falls from a hook: fuller and more folded towards the hem."""
            q, rows = random.Random(seed), []
            a, b, c = (q.uniform(0, 6.3) for _ in range(3))
            for y, w, d in ((0.03, 0.03, 0.018), (-0.01, 0.075, 0.04), (-0.06, 0.13, 0.055), (-0.14, 0.17, 0.065), (-0.3, 0.165, 0.07), (-0.3 - (long - 0.3) * 0.5, 0.17, 0.075), (-long + 0.02, wide, 0.085), (-long, wide * 0.99, 0.082)):
                k = min(1, -y / long * 1.3) if y < 0 else 0
                ring = []
                for i in range(44):
                    t = 2 * math.pi * i / 44
                    f = 1 + k * (0.1 * math.sin(5 * t + a) + 0.075 * math.sin(9 * t + b) + 0.03 * math.sin(14 * t + c))
                    ring.append((x + w * f * math.cos(t), y, max(0.004, 0.075 + d * f * math.sin(t))))
                rows.append(ring)
            loft(rows, skin, crease=70)
            for e in (-1, 1):                                    # the sleeves
                tube(curve([(x + e * 0.1, -0.09, 0.08), (x + e * 0.17, -0.2, 0.09), (x + e * 0.18, -0.42, 0.105), (x + e * 0.165, -0.64, 0.12)], 4), lambda t: 0.052 - 0.012 * t + 0.003 * math.sin(17 * t), skin, 10)
            tube(curve([(x - 0.05, 0.0, 0.09), (x - 0.035, -0.05, 0.13), (x, -0.1, 0.145), (x + 0.035, -0.05, 0.13), (x + 0.05, 0.0, 0.09)], 4), 0.014, skin, 7)
            def front(px, y):                                    # the cloth in front, at (px, y)
                j = next(j for j in range(len(rows)) if rows[j][0][1] <= y)
                near = [min((p for p in rows[i] if p[2] > 0.075), key=lambda p: abs(p[0] - px)) for i in (j - 1, j)]
                t = (near[0][1] - y) / (near[0][1] - near[1][1])
                return px, y, near[0][2] * (1 - t) + near[1][2] * t
            with using(dens=5):
                tube([front(x + 0.05, y) for y in np.linspace(-0.13, -long + 0.004, 14)], 0.0045, skin, 6)
            for k in range(4):                                   # it buttons up on the left
                lathe([(0, 0.013), (0.005, 0.012), (0.005, 0.0)], "ink", 10, front(x + 0.025, -0.2 - 0.15 * k), (0, 0, 1), caps=False)
        hung(-0.2, "denim", 0.94, 0.2, 5)
        hung(0.2, "sand", 1.06, 0.215, 8)
        tube(curve([(0.045, -0.62, 0.05), (0.05, -0.3, 0.05), (0.07, -0.02, 0.055), (0.085, 0.045, 0.06), (0.1, -0.02, 0.07), (0.105, -0.35, 0.085), (0.11, -0.78, 0.085)], 5), lambda t: 0.024 + 0.006 * math.sin(23 * t), "berry", 9)
        with at(0.29, -0.03, 0.045, 0, 0, 3):                    # an umbrella by its handle
            tube(curve([(-0.045, -0.05, 0), (-0.04, -0.005, 0), (-0.018, 0.012, 0), (0, -0.01, 0), (0, -0.15, 0)], 4), 0.009, "tan", 8)
            tube([(0, -0.13 - 0.62 * k / 8, 0) for k in range(9)], lambda t: 0.006 + 0.024 * (1 - t) ** 0.6 * min(1, t * 9 + 0.35), "ink", 10)
            tube([(0, -0.74, 0), (0, -0.8, 0)], 0.004, "zinc", 6)


def small_things():
    # bins with crumpled paper
    for agent, x, z in (("nora", -0.52, 0.74), ("bram", -1.02, 0.42), ("lotte", 0.52, 0.74)):
        with seat_frame(agent), at(x, 0, z):
            lathe([(0, 0.1), (0.004, 0.105), (0.29, 0.135), (0.295, 0.137), (0.295, 0.132), (0.01, 0.1)], "steel" if agent != "lotte" else "white", 20, out=False)
            for k in range(4):
                cushion((DICE.uniform(-0.05, 0.05), 0.2 + 0.03 * k, DICE.uniform(-0.05, 0.05)), (0.08, 0.07, 0.075), "paper", 0, 5, 3, 0.035, 20 + k, turn=40 * k)["crease"] = 12.0
    # things on the window sills
    sill = SILL + 0.0125
    with at(0, sill, Z0 - 0.045):
        plant_sill(-0.4, 0, 0)
        for k, (x, h, r, s) in enumerate(((2.0, 0.2, 0.055, "teal"), (2.14, 0.13, 0.05, "terracotta"), (0.62, 0.17, 0.05, "ceramic"))):
            with at(x, 0, 0.0):
                vase([(0, r * 0.7), (0.005, r * 0.8), (h * 0.45, r), (h * 0.8, r * 0.55), (h, r * 0.62), (h - 0.001, r * 0.54)], s)
        with at(1.6, 0, 0.0):
            books(0, 0.24, 0, 0.06, 12, (0.18, 0.22), 0.13)
        with at(3.4, 0, 0, 0):
            plant_calathea(0, 0, 0.01, 0.5, 200, "terracotta")
    radiator(2.05, 1.3)
    radiator(0.05, 1.0)
    # sockets, conduit, a duct
    for x, y, z, t in ((X0 + 0.003, 0.3, -0.75, 90), (X1 - 0.003, 0.3, -0.9, -90), (X0 + 0.003, 0.3, 1.4, 90)):
        with at(x, y, z, t):
            box((0, 0, 0.004), (0.15, 0.08, 0.009), "white", 0.002)
            for k in (-1, 1):
                lathe([(0, 0.021), (0.001, 0.02)], "pale", 14, (k * 0.036, 0, 0.0088), (0, 0, 1))
    for z, x in ((-1.0, X0 + 0.012), (-0.95, X1 - 0.012)):
        tube([(x, 1.6 if x < 0 else 0.34, z), (x, TOP - 0.02, z)], 0.009, "zinc", 7)
    with using(dens=0.8):
        n, rows = 22, []
        for k in range(47):
            q = 0.128 + (0.004 if k % 4 == 0 else 0)
            rows.append([(4.35 + q * math.cos(2 * math.pi * i / n), 3.12 + q * math.sin(2 * math.pi * i / n), Z1 - 5.6 * k / 46) for i in range(n)])
        loft(rows, "zinc", crease=30)
        with at(4.35, 2.99, -0.2, 0, 90):
            sheet("vent", 0.3, 0.14)
        for z in (2.6, 0.6, -1.4):
            tube([(4.35 + 0.14 * math.cos(a), 3.12 + 0.14 * math.sin(a), z) for a in (math.radians(b) for b in range(180, 361, 20))], 0.006, "zinc", 4)
            for k in (-1, 1):
                tube([(4.35 + k * 0.14, 3.12, z), (4.35 + k * 0.14, TOP, z)], 0.004, "zinc", 4)
    # on the piers and the right wall
    with at(1.05, 1.62, Z0 + 0.003):
        frame("poster2", 0.29, 0.406, "black", wide=0.014)
    for name, w, h, y, z in (("poster1", 0.5, 0.7, 1.72, -2.62), ("poster3", 0.36, 0.27, 1.62, -3.12)):
        with at(X1 - 0.003, y, z, -90):
            frame(name, w, h, "black" if name == "poster1" else "pale oak", wide=0.016)
    plant_tall(-2.62, -3.12, 40, 4600, "d", 0.98, "ceramic", 0.19, 0.34)


def plant_sill(x, y, z):
    with at(x, y, z, 30, scale=0.42):
        scan("pot", "potted_plant_02", 700, ("_pot",))
        lathe([(0.29, 0.19), (0.3, 0.0)], "soil", 14, caps=False, out=False)
        with at(1.0, 0.27, 0, scale=1.0):
            scan("calathea", "calathea_orbifolia_01", 1500, ("_a",), material="leaves")


def ways():
    links = LAYOUT["links"]
    for n, (x, z) in LAYOUT["way"].items():
        anchor(f"way.{n}", x, 0, z, to=sorted({b if a == int(n) else a for a, b in links if int(n) in (a, b)}))
    for name, s in LAYOUT["spots"].items():
        if name.startswith("stand."):
            anchor(name, *s["at"], s["turn"], way=s["way"])
    for agent in AGENTS:
        with seat_frame(agent):
            anchor(f"seat.{agent}")
            anchor(f"letter.{agent}", *LAYOUT["work"]["letter"])
            for kind in ("stand", "visit"):
                x, z, turn, way = LAYOUT[kind][agent]
                anchor(f"{kind}.{agent}", x, 0, z, turn, way=way)
    for name, c in LAYOUT["cam"].items():
        eye, look = Vector(c["eye"]), Vector(c["look"])
        if c.get("seat"):
            with seat_frame(c["seat"]):
                eye, look = here() @ eye, here() @ look
        ANCHORS[f"cam.{name}"] = (looking(eye, look), {"fov": c["fov"], "look": [round(q, 3) for q in look]})


def looking(eye, look):
    """A camera at `eye`: it looks along its own -z, as in glTF, three and Blender."""
    z = (Vector(eye) - Vector(look)).normalized()
    x = Vector((0, 1, 0)).cross(z).normalized()
    m = Matrix((x, z.cross(x), z)).transposed().to_4x4()
    return Matrix.Translation(eye) @ m


def furnish():
    shell()
    entrance()
    mailbox()
    owner()
    with using(dens=1.9):
        for person in (lotte, bram, ines, victor, nora):
            person()
    perch()
    clock()
    pendants()
    lounge()
    shelves()
    coats()
    board()
    small_things()
    ways()

# ---------------------------------------------------------------- from pieces to one mesh
KINDS = ("floor", "brick", "wood", "cloth", "props", "leaves")      # these carry the baked light, on UV1
LOOSE = ("lamp.", "screen.", "clock.")                              # these do not: they shine, or turn


def corner_normals(v, t, crease):
    """One normal per corner: neighbours count by their area, and only when the edge between them is soft."""
    p = v[t]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    area = np.linalg.norm(n, axis=1)
    unit = n / np.maximum(area, 1e-20)[:, None]
    flat = t.reshape(-1)
    order = np.argsort(flat, kind="stable")
    tri = order // 3
    starts = np.flatnonzero(np.r_[True, np.diff(flat[order]) != 0])
    counts = np.diff(np.r_[starts, len(flat)])
    size = np.repeat(counts, counts)                                # corners that meet at this corner's vertex
    first = np.repeat(starts, counts)
    a = np.repeat(np.arange(len(flat)), size)
    b = np.arange(len(a)) - np.repeat(np.cumsum(size) - size, size) + first[a]
    ta, tb = tri[a], tri[b]
    ok = (unit[ta] * unit[tb]).sum(1) >= np.cos(np.radians(crease))[ta] - 1e-6
    total = np.zeros((len(flat), 3))
    w = n[tb] * (area[tb] * ok)[:, None]
    for k in range(3):
        total[:, k] = np.bincount(a, w[:, k], len(flat))
    out = np.empty_like(total)
    out[order] = total / np.maximum(np.linalg.norm(total, axis=1, keepdims=True), 1e-20)
    return out.reshape(-1, 3, 3)


def gathered(parts):
    """Pieces of one kind as arrays."""
    base = np.cumsum([0] + [len(p["v"]) for p in parts])
    out = {"v": np.concatenate([p["v"] for p in parts]), "t": np.concatenate([p["t"] + b for p, b in zip(parts, base)]), "uv": np.concatenate([p["uv"] for p in parts]), "chart": np.concatenate([p["chart"] for p in parts]),
           "tint": np.concatenate([p["tint"] for p in parts]), "part": np.repeat(np.arange(len(parts)), [len(p["t"]) for p in parts]),
           "crease": np.repeat([p["crease"] for p in parts], [len(p["t"]) for p in parts]).astype(float), "dens": np.repeat([p["dens"] for p in parts], [len(p["t"]) for p in parts]).astype(float)}
    return out


def eyes():
    """Where a camera may stand: in front of the room and between the desks."""
    grid = [(x, y, z) for x in (-3.9, -1.5, 0.2, 1.6, 3.9) for y, z in ((2.2, 7.2), (1.0, 3.3), (2.9, 3.0), (1.6, 1.2), (1.5, -0.75), (2.3, -0.7))]
    return [Vector(e) for e in grid]


def seen(d, tree):
    """Which triangles at least one eye can see."""
    p = d["v"][d["t"]]
    mid = p.mean(1)
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
    keep = np.zeros(len(mid), bool)
    spots = [mid] + [mid * 0.12 + p[:, k] * 0.88 for k in range(3)]
    for eye in eyes():
        for s in spots:
            to = np.array(eye) - s
            far = np.linalg.norm(to, axis=1)
            to /= far[:, None]
            for i in np.flatnonzero(~keep & ((n * to).sum(1) > 0.01)):
                o = Vector(s[i] + n[i] * 0.0015)
                keep[i] = tree.ray_cast(o, Vector(to[i]), far[i] - 0.01)[0] is None
    near = np.zeros(len(d["v"]), bool)                           # a triangle between those one sees stays: no holes
    near[d["t"][keep]] = True
    return keep | near[d["t"]].all(1)


def assemble():
    """One object for all that carries baked light, one for the rest."""
    keys = list(PARTS)
    lit = [k for k in keys if k[1] in KINDS and not k[0].startswith(LOOSE)]
    data = {k: gathered(PARTS[k]) for k in keys}
    solid = [data[k] for k in lit if k[0] in ("room", "door") and k[1] != "leaves"]
    base = np.cumsum([0] + [len(d["v"]) for d in solid])
    tree = BVHTree.FromPolygons(np.concatenate([d["v"] for d in solid]).tolist(), np.concatenate([d["t"] + b for d, b in zip(solid, base)]).tolist())
    for k in lit:
        if k[0] == "room" and k[1] != "leaves":
            d, keep = data[k], seen(data[k], tree)
            print("seen", k, int(keep.sum()), "of", len(keep), flush=True)
            for name in ("t", "uv", "chart", "part", "crease", "dens"):
                d[name] = d[name][keep]
    for name, group in (("room", lit), ("rest", [k for k in keys if k not in lit])):
        ds = [data[k] for k in group]
        base = np.cumsum([0] + [len(d["v"]) for d in ds])
        v = np.concatenate([d["v"] for d in ds])
        t = np.concatenate([d["t"] + b for d, b in zip(ds, base)])
        n = np.concatenate([corner_normals(d["v"], d["t"], d["crease"]) for d in ds])
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(v.tolist(), [], t.tolist())
        kinds = sorted({k[1] for k in group}, key=lambda k: (KINDS + ("glass", "lamp", "screen")).index(k))
        for k in kinds:
            mesh.materials.append(material(k))
        mesh.polygons.foreach_set("material_index", np.concatenate([np.full(len(d["t"]), kinds.index(k[1])) for k, d in zip(group, ds)]).astype(np.int32))
        mesh.polygons.foreach_set("use_smooth", np.ones(len(t), bool))
        mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", np.concatenate([d["uv"] for d in ds]).astype(np.float32).ravel())
        c = mesh.color_attributes.new("tint", "FLOAT_COLOR", "POINT")
        c.data.foreach_set("color", np.concatenate([np.c_[d["tint"], np.ones(len(d["v"]))] for d in ds]).astype(np.float32).ravel())
        for attr, values in (("node", np.concatenate([np.full(len(d["t"]), i) for i, d in enumerate(ds)])), ("part", np.concatenate([d["part"] + 100000 * i for i, d in enumerate(ds)]))):
            mesh.attributes.new(attr, "INT", "FACE").data.foreach_set("value", values.astype(np.int32))
        mesh.attributes.new("dens", "FLOAT", "FACE").data.foreach_set("value", np.concatenate([d["dens"] for d in ds]).astype(np.float32))
        mesh.attributes.new("chart", "FLOAT2", "CORNER").data.foreach_set("vector", np.concatenate([d["chart"] for d in ds]).astype(np.float32).ravel())
        mesh.normals_split_custom_set(n.reshape(-1, 3).tolist())
        mesh.update()
        ob = bpy.data.objects.new(name, mesh)
        ob["keys"] = json.dumps(group)
        bpy.context.scene.collection.objects.link(ob)
        print(name, len(t), "triangles", {"/".join(k): len(d["t"]) for k, d in zip(group, ds)}, flush=True)


def unwrap(margin):
    """UV1: round and soft shapes as they unroll, the others by the angle of their faces; scaled by how much light detail a piece deserves, packed."""
    ob = bpy.data.objects["room"]
    mesh = ob.data
    mesh.uv_layers.new(name="light", do_init=False)
    mesh.uv_layers.active = mesh.uv_layers["light"]
    bpy.context.view_layer.objects.active = ob
    ob.select_set(True)
    n = len(mesh.polygons)
    co, own, uv, dens = np.empty(len(mesh.vertices) * 3, np.float32), np.empty(n * 6, np.float32), np.empty(n * 6, np.float32), np.empty(n, np.float32)
    mesh.vertices.foreach_get("co", co)
    mesh.attributes["chart"].data.foreach_get("vector", own)
    mesh.attributes["dens"].data.foreach_get("value", dens)
    own = own.reshape(n, 3, 2)
    ours = ~np.isnan(own[:, 0, 0])
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.polygons.foreach_set("select", ~ours)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(72), margin_method="ADD", rotate_method="AXIS_ALIGNED", island_margin=0.0, area_weight=0.0, correct_aspect=False, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    layer = mesh.uv_layers["light"].data
    layer.foreach_get("uv", uv)
    q = uv.reshape(n, 3, 2)
    area = lambda q: np.abs((q[:, 1, 0] - q[:, 0, 0]) * (q[:, 2, 1] - q[:, 0, 1]) - (q[:, 1, 1] - q[:, 0, 1]) * (q[:, 2, 0] - q[:, 0, 0])) / 2
    t = np.empty(n * 3, np.int32)
    mesh.loops.foreach_get("vertex_index", t)
    p = co.reshape(-1, 3)[t.reshape(-1, 3)]
    metres = np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1) / 2
    q[ours] = own[ours] * math.sqrt(area(q[~ours]).sum() / metres[~ours].sum())
    layer.foreach_set("uv", (q * dens[:, None, None]).astype(np.float32).ravel())
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(rotate=True, rotate_method="AXIS_ALIGNED", scale=True, merge_overlap=False, margin_method="FRACTION", margin=margin, shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.uv_layers.active = mesh.uv_layers["UVMap"]
    layer = mesh.uv_layers["light"].data
    layer.foreach_get("uv", uv)
    q = uv.reshape(-1, 3, 2)
    a, b = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]
    print(f"light map: {np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum() / 2:.0%} used, {uv.min():.4f}..{uv.max():.4f}, {math.sqrt(area(q)[dens == 1].sum() / metres[dens == 1].sum()) * 2048:.0f} pixels a metre in 2048 at density 1", flush=True)


# ---------------------------------------------------------------- matter and light
def picture(file, data=False):
    im = bpy.data.images.load(str(file), check_existing=True)
    im.colorspace_settings.name = "Non-Color" if data else "sRGB"
    return im


def material(kind):
    m = bpy.data.materials.get(kind)
    if m:
        return m
    m = bpy.data.materials.new(kind)
    m.use_nodes = True
    t, bsdf = m.node_tree, m.node_tree.nodes["Principled BSDF"]

    def tex(name, data=False):
        n = t.nodes.new("ShaderNodeTexImage")
        n.image = picture(WORK / "tex" / f"{name}.png", data)
        t.links.new(uv.outputs[0], n.inputs[0])
        return n.outputs[0]
    uv = t.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    if kind == "glass":
        out = t.nodes["Material Output"]
        mix, clear, shiny, f = t.nodes.new("ShaderNodeMixShader"), t.nodes.new("ShaderNodeBsdfTransparent"), t.nodes.new("ShaderNodeBsdfGlossy"), t.nodes.new("ShaderNodeFresnel")
        shiny.inputs["Roughness"].default_value = 0.01
        t.links.new(f.outputs[0], mix.inputs[0])
        t.links.new(clear.outputs[0], mix.inputs[1])
        t.links.new(shiny.outputs[0], mix.inputs[2])
        t.links.new(mix.outputs[0], out.inputs[0])
        return m
    if kind == "screen":
        bsdf.inputs["Base Color"].default_value = (0.005, 0.006, 0.007, 1)
        bsdf.inputs["Roughness"].default_value = 0.15
        bsdf.inputs["Emission Color"].default_value = (0.35, 0.5, 0.62, 1)
        bsdf.inputs["Emission Strength"].default_value = 0.8
        return m
    if kind == "lamp":
        bsdf.inputs["Base Color"].default_value = (1, 0.93, 0.8, 1)
        return m
    base = tex("props" if kind in ("props", "leaves") else kind)
    tint, mul = t.nodes.new("ShaderNodeAttribute"), t.nodes.new("ShaderNodeMix")
    tint.attribute_name, mul.data_type, mul.blend_type = "tint", "RGBA", "MULTIPLY"
    mul.inputs[0].default_value = 1
    t.links.new(base, mul.inputs[6])
    t.links.new(tint.outputs[0], mul.inputs[7])
    t.links.new(mul.outputs[2], bsdf.inputs["Base Color"])
    if kind in ("props", "leaves"):
        part = t.nodes.new("ShaderNodeSeparateColor")
        t.links.new(tex("props-orm", True), part.inputs[0])
        t.links.new(part.outputs[1], bsdf.inputs["Roughness"])
        t.links.new(part.outputs[2], bsdf.inputs["Metallic"])
    else:
        bsdf.inputs["Roughness"].default_value = ROUGH[kind]
        n = t.nodes.new("ShaderNodeNormalMap")
        n.uv_map = "UVMap"
        if (WORK / "tex" / f"{kind}-n.png").exists():
            t.links.new(tex(f"{kind}-n", True), n.inputs["Color"])
            t.links.new(n.outputs[0], bsdf.inputs["Normal"])
    return m


ROUGH = {"floor": 0.2, "brick": 0.88, "wood": 0.5, "cloth": 0.95}
SUN = {"day": {"towards": (-0.50, 0.62, -0.80), "strength": 10.0, "colour": (1.0, 0.89, 0.74)}, "night": {"towards": (0.75, 0.3, -0.8), "strength": 0.0, "colour": (1, 1, 1)}}
SKY = {"day": 1.5, "night": 0.18}
FRONT = {"day": (1.9, (1.0, 0.985, 0.96)), "night": (0.12, (1.0, 0.86, 0.7))}     # the light from the side one looks from


def world(mode):
    """The sky of the scan, turned so that its own sun is behind ours, which is taken out."""
    w = bpy.data.worlds.new(mode)
    bpy.context.scene.world = w
    w.use_nodes = True
    t = w.node_tree
    im = picture(WORK / "raw/h" / f"{SKIES[mode]}.exr", True)
    im.colorspace_settings.name = "Linear Rec.709"
    px = np.empty(im.size[0] * im.size[1] * 4, np.float32)
    im.pixels.foreach_get(px)
    px = px.reshape(im.size[1], im.size[0], 4)[::8, ::8, :3].sum(2)
    y, x = np.unravel_index(px.argmax(), px.shape)
    ours = SUN[mode]["towards"]
    # Blender: u = 0.5 - atan2(y, x) / 2 pi  (z up); ours: x -> x, -z -> y
    theirs = (0.5 - (x + 0.5) / px.shape[1]) * 2 * math.pi
    turn = theirs - math.atan2(-ours[2], ours[0])
    co, sep, comb, rot = (t.nodes.new(n) for n in ("ShaderNodeTexCoord", "ShaderNodeSeparateXYZ", "ShaderNodeCombineXYZ", "ShaderNodeVectorRotate"))
    env, neg = t.nodes.new("ShaderNodeTexEnvironment"), t.nodes.new("ShaderNodeMath")
    neg.operation = "MULTIPLY"
    neg.inputs[1].default_value = -1
    env.image = im
    rot.rotation_type, rot.inputs["Angle"].default_value = "Z_AXIS", turn
    t.links.new(co.outputs["Generated"], sep.inputs[0])
    t.links.new(sep.outputs[2], neg.inputs[0])
    t.links.new(sep.outputs[0], comb.inputs[0])
    t.links.new(neg.outputs[0], comb.inputs[1])
    t.links.new(sep.outputs[1], comb.inputs[2])
    t.links.new(comb.outputs[0], rot.inputs["Vector"])
    t.links.new(rot.outputs[0], env.inputs[0])
    dim, up, mix = t.nodes.new("ShaderNodeVectorMath"), t.nodes.new("ShaderNodeMath"), t.nodes.new("ShaderNodeMix")
    dim.operation = "MINIMUM"                                    # their sun
    dim.inputs[1].default_value = (3.0, 3.0, 3.2)
    up.operation = "GREATER_THAN"
    up.inputs[1].default_value = -0.02
    mix.data_type = "RGBA"
    mix.inputs[6].default_value = (0.16, 0.14, 0.125, 1) if mode == "day" else (0.05, 0.045, 0.045, 1)
    if mode == "night":                                          # a little later than the scan: the red is gone
        blue = t.nodes.new("ShaderNodeVectorMath")
        blue.operation, blue.inputs[1].default_value = "MULTIPLY", (0.42, 0.72, 1.12)
        t.links.new(env.outputs[0], blue.inputs[0])
        env = blue
    t.links.new(env.outputs[0], dim.inputs[0])
    t.links.new(sep.outputs[1], up.inputs[0])
    t.links.new(up.outputs[0], mix.inputs[0])
    t.links.new(dim.outputs[0], mix.inputs[7])
    back = t.nodes["Background"]
    t.links.new(mix.outputs[2], back.inputs[0])
    back.inputs[1].default_value = SKY[mode]
    w.cycles.sampling_method = "MANUAL"
    w.cycles.sample_map_resolution = 1024
    s = SUN[mode]
    if s["strength"]:
        ob = lamp_object("sun", "SUN", looking((0, 0, 0), -Vector(s["towards"])), s["strength"], s["colour"])
        ob.data.angle = math.radians(0.8)


def lamp_object(name, kind, m, power, colour, size=None):
    d = bpy.data.lights.new(name, kind)
    d.energy, d.color = power, colour
    if size and kind == "AREA":
        d.shape, d.size, d.size_y = "RECTANGLE", *size
    elif size:
        d.shadow_soft_size = size
    ob = bpy.data.objects.new(name, d)
    ob.matrix_world = m
    bpy.context.scene.collection.objects.link(ob)
    return ob


WARM, LAMP = (1.0, 0.74, 0.47), (1.0, 0.79, 0.56)      # as a camera set for the evening sees them


def light(mode):
    """The sun and sky through the glass; in the evening the lamps, the screens and the last blue outside."""
    world(mode)
    # doors for the light: Cycles then looks for the sky where it is
    for a, b, _ in WINDOWS:
        ob = lamp_object("portal", "AREA", looking(((a + b) / 2, (SILL + HEAD) / 2, Z0 - 0.25), ((a + b) / 2, (SILL + HEAD) / 2, 0)), 1, (1, 1, 1), (b - a, HEAD - SILL))
        ob.data.cycles.is_portal = True
    m = looking((0, (TOP + EAVE) / 2 + 0.05, (EDGE + Z0) / 2), (0, 0, (EDGE + Z0) / 2 + 0.36))
    ob = lamp_object("portal", "AREA", m, 1, (1, 1, 1), (X1 - X0, 1.65))
    ob.data.cycles.is_portal = True
    power, colour = FRONT[mode]
    #  the wall behind the eye: a tall window onto the north in the day, a lit corridor in the evening
    ob = lamp_object("front", "AREA", looking((0, 1.9, Z1 + 0.3), (0, 1.2, 0)), power * 9.0 * 2.6 * math.pi, colour, (9.0, 2.6))
    ob.visible_camera = False
    if mode == "day":                                            # the wall with the mailbox has no window near: a soft light on it alone, as a photographer would set
        ob = lamp_object("fill", "AREA", looking((0.6, 2.5, 1.2), (-5, 1.1, -1.7)), 13, colour, (1.6, 1.0))
        ob.visible_camera, ob.data.spread = False, math.radians(50)
    if mode == "night":
        spots = json.loads(bpy.context.scene["spots"])
        for name, (p, _) in spots.items():
            room = name.startswith("room.")
            lamp_object(f"lamp {name}", "POINT", Matrix.Translation(p), 80 if room else 24, WARM if not room else LAMP, 0.045 if room else 0.018)
        for k in range(5):                                       # cloth lets some of it through: the shade itself is a lamp
            a = 2 * math.pi * k / 5
            lamp_object("shade", "POINT", Matrix.Translation(Vector(spots["floor"][0]) + Vector((0.25 * math.cos(a), 0.0, 0.25 * math.sin(a)))), 1.3, WARM, 0.03)
        for key, m in json.loads(bpy.context.scene["pivots"]).items():
            if key.startswith("screen."):
                ob = lamp_object(key, "AREA", Matrix(m) @ Matrix.Translation((0, 0, 0.004)) @ Matrix.Rotation(math.pi, 4, "Y"), 1.8, (0.62, 0.8, 1.0), (0.5, 0.3))
                ob.visible_camera = False


def cycles(samples, w=None, h=None, bounces=8):
    s = bpy.context.scene
    s.render.engine = "CYCLES"
    s.cycles.device, s.cycles.samples, s.cycles.use_adaptive_sampling = "CPU", samples, True
    s.cycles.adaptive_threshold = 0.02
    s.cycles.max_bounces, s.cycles.diffuse_bounces, s.cycles.glossy_bounces, s.cycles.transparent_max_bounces = bounces, bounces, 4, 8
    s.cycles.sample_clamp_indirect, s.cycles.caustics_reflective, s.cycles.caustics_refractive = 8.0, False, False
    s.cycles.use_denoising = True
    s.cycles.denoiser = "OPENIMAGEDENOISE"
    s.render.threads_mode, s.render.threads = "FIXED", 9
    s.render.use_persistent_data = True
    if w:
        s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = w, h, 100
    return s


def dome():
    """The picture of the roofs, far behind the glass."""
    v, t, uv = [], [], []
    n, m = 24, 10
    for j in range(m + 1):
        for i in range(n + 1):
            a, e = math.radians(VIEW["wide"] * (2 * i / n - 1)), math.radians(VIEW["low"] + (VIEW["high"] - VIEW["low"]) * j / m)
            v.append((40 * math.sin(a) * math.cos(e), VIEW["eye"][1] + 40 * math.sin(e), VIEW["eye"][2] - 40 * math.cos(a) * math.cos(e)))
    for j in range(m):
        for i in range(n):
            a = j * (n + 1) + i
            for q in ((a, a + 1, a + n + 2), (a, a + n + 2, a + n + 1)):
                t.append(q)
                uv.append([(k % (n + 1) / n, k // (n + 1) / m) for k in q])
    return np.array(v), np.array(t), np.array(uv, float)


VIEW = {"eye": (0.0, 1.8, 1.0), "wide": 58, "low": -20, "high": 40, "size": (2048, 1060)}


def opened(work, mode=None):
    bpy.ops.wm.open_mainfile(filepath=str(work / "room.blend"))
    if mode:
        light(mode)
        file = work / f"view-{mode}.exr"
        if file.exists():
            v, t, uv = dome()
            mesh = bpy.data.meshes.new("view")
            mesh.from_pydata(v.tolist(), [], t.tolist())
            mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", uv.astype(np.float32).ravel())
            m = bpy.data.materials.new("view")
            m.use_nodes = True
            nodes, links = m.node_tree.nodes, m.node_tree.links
            tex, e = nodes.new("ShaderNodeTexImage"), nodes.new("ShaderNodeEmission")
            tex.image = picture(file, True)
            tex.image.colorspace_settings.name = "Linear Rec.709"
            links.new(tex.outputs[0], e.inputs[0])
            links.new(e.outputs[0], nodes["Material Output"].inputs[0])
            mesh.materials.append(m)
            ob = bpy.data.objects.new("view", mesh)
            bpy.context.scene.collection.objects.link(ob)
            ob.visible_diffuse = ob.visible_shadow = False
        bpy.data.objects["rest"].visible_shadow = bpy.data.objects["rest"].visible_diffuse = False      # glass and bulbs let the light through
        if mode == "night":
            for name, colour, power in (("lamp", (1.0, 0.68, 0.38, 1), 9.0),):
                bsdf = bpy.data.materials[name].node_tree.nodes["Principled BSDF"]
                bsdf.inputs["Emission Color"].default_value, bsdf.inputs["Emission Strength"].default_value = colour, power


def camera(name):
    a = json.loads(bpy.context.scene["anchors"])[f"cam.{name}"]
    d = bpy.data.cameras.new(name)
    d.sensor_fit, d.angle, d.clip_start = "VERTICAL", math.radians(a[1]["fov"]), 0.05
    ob = bpy.data.objects.new(name, d)
    ob.matrix_world = Matrix(a[0])
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.scene.camera = ob
    return ob


# ---------------------------------------------------------------- the steps
def build(work, margin="0.0011"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    furnish()
    for obs in SCANNED.values():
        for o in obs:
            bpy.data.objects.remove(o)
    assemble()
    s = bpy.context.scene
    s["anchors"] = json.dumps({k: ([list(r) for r in m], e) for k, (m, e) in ANCHORS.items()})
    s["pivots"] = json.dumps({k: [list(r) for r in m] for k, m in PIVOTS.items()})
    s["spots"] = json.dumps({k: (list(p), list(d)) for k, (p, d) in SPOTS.items()})
    unwrap(float(margin))
    bpy.ops.wm.save_as_mainfile(filepath=str(work / "room.blend"), compress=True)


def look(work, mode, name="home", size="1440x900", samples="64"):
    opened(work, mode)
    camera(name)
    s = cycles(int(samples), *map(int, size.split("x")))
    s.view_settings.view_transform = "AgX"
    s.render.image_settings.file_format = "PNG"
    s.render.filepath = str(work / f"look-{mode}-{name}.png")
    bpy.ops.render.render(write_still=True)


def saved(a, path):
    """A float picture (rows from the bottom) as an EXR."""
    h, w = a.shape[:2]
    im = bpy.data.images.new(path.stem, w, h, alpha=False, float_buffer=True)
    im.pixels.foreach_set(np.concatenate([a, np.ones((h, w, 1))], 2).astype(np.float32).ravel())
    im.filepath_raw, im.file_format = str(path), "OPEN_EXR"
    im.save()
    return im


def denoised(im, path):
    """Open Image Denoise, as Cycles calls it: the picture is drawn once more, shining on a square (the compositor hangs here)."""
    s = bpy.data.scenes.new("clean")
    bpy.context.window.scene = s
    s.camera = ob = bpy.data.objects.new("clean", bpy.data.cameras.new("clean"))
    ob.data.type, ob.data.ortho_scale, ob.location = "ORTHO", 2, (0, 0, 1)
    s.collection.objects.link(ob)
    square, m = bpy.data.meshes.new("clean"), bpy.data.materials.new("clean")
    square.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    square.uv_layers.new(name="UVMap").data.foreach_set("uv", (0, 0, 1, 0, 1, 1, 0, 1))
    m.use_nodes = True
    t = m.node_tree
    n, e = t.nodes.new("ShaderNodeTexImage"), t.nodes.new("ShaderNodeEmission")
    n.image, n.interpolation = im, "Closest"
    t.links.new(n.outputs[0], e.inputs[0])
    t.links.new(e.outputs[0], t.nodes["Material Output"].inputs[0])
    square.materials.append(m)
    s.collection.objects.link(bpy.data.objects.new("square", square))
    cycles(1, *im.size)
    s.cycles.filter_width, s.cycles.sample_clamp_indirect = 0.01, 0
    s.render.image_settings.file_format, s.render.image_settings.color_depth = "OPEN_EXR", "16"
    s.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def bake(work, mode, size="2048", samples="128"):
    """The light that falls on every surface (direct and bounced, not its colour), divided by pi as Blender does."""
    opened(work, mode)
    s = cycles(int(samples))
    s.cycles.use_denoising = False
    s.cycles.sample_clamp_indirect = 8.0 if mode == "day" else 0.8       # small bright lamps: a lucky ray would leave a white fleck
    ob = bpy.data.objects["room"]
    size = int(size)
    im = bpy.data.images.new("light", size, size, alpha=True, float_buffer=True)
    im.colorspace_settings.name = "Non-Color"
    for m in ob.data.materials:                                  # matt surfaces: baked light has no direction
        t, bsdf = m.node_tree, m.node_tree.nodes["Principled BSDF"]
        for k in ("Metallic", "Normal", "Roughness"):
            for link in list(bsdf.inputs[k].links):
                t.links.remove(link)
        bsdf.inputs["Metallic"].default_value, bsdf.inputs["Specular IOR Level"].default_value, bsdf.inputs["Roughness"].default_value = 0.0, 0.0, 1.0
        n, uv = t.nodes.new("ShaderNodeTexImage"), t.nodes.new("ShaderNodeUVMap")
        uv.uv_map = "light"
        t.links.new(uv.outputs[0], n.inputs[0])
        n.image = im
        t.nodes.active = n
    for o in bpy.context.scene.objects:
        o.select_set(o == ob)
    bpy.context.view_layer.objects.active = ob
    bpy.data.objects["rest"].hide_render = True                  # glass, bulbs and screens neither take nor stop light
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, margin=6, margin_type="EXTEND", use_clear=True, uv_layer="light")
    a = np.empty(size * size * 4, np.float32)
    im.pixels.foreach_get(a)
    a = a.reshape(size, size, 4)
    a[..., :3] = filled(np.clip(a[..., :3], 0, 60), a[..., 3] > 0)
    print("baked", mode, "median", np.median(a[..., :3]), "p99", np.percentile(a[..., :3], 99), "max", a[..., :3].max(), flush=True)
    denoised(saved(a[..., :3], work / f"light-{mode}-raw.exr"), work / f"light-{mode}.exr")


def filled(a, known):
    """Unknown pixels take the mean of their neighbours, coarser and coarser: no dark edge can bleed in."""
    w = known.astype(np.float32)[..., None]
    if w.min() > 0 or a.shape[0] < 4:
        return a
    s = a * w
    half = lambda q: q[0::2, 0::2] + q[1::2, 0::2] + q[0::2, 1::2] + q[1::2, 1::2]
    cs, cw = half(s), half(w)
    small = filled(cs / np.maximum(cw, 1e-6), cw[..., 0] > 0)
    return np.where(w > 0, a, small.repeat(2, 0).repeat(2, 1))


def env(work, mode, size="1024", samples="128"):
    """The room seen from its middle, all around: the light and the reflections of what moves."""
    opened(work, mode)
    d = bpy.data.cameras.new("env")
    d.type = "PANO"
    d.panorama_type = "EQUIRECTANGULAR"
    ob = bpy.data.objects.new("env", d)
    ob.matrix_world = looking(LAYOUT["middle"], Vector(LAYOUT["middle"]) + Vector((1, 0, 0)))     # three: the middle of the picture is +x
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.scene.camera = ob
    for o in bpy.context.scene.objects:
        if o.name.startswith("front"):
            o.visible_camera = True
    s = cycles(int(samples), int(size), int(size) // 2)
    s.render.image_settings.file_format, s.render.image_settings.color_depth = "OPEN_EXR", "16"
    s.render.filepath = str(work / f"env-{mode}.exr")
    bpy.ops.render.render(write_still=True)

# ---------------------------------------------------------------- outside: Brussels roofs, and a repeater among them
OUT = {"clay": ("clay_roof_tiles_03", 2.6), "old clay": ("clay_roof_tiles_02", 2.5), "slates": ("roof_slates_02", 3.0, 2.4), "red wall": ("red_brick_03", 1.0), "pale wall": ("brick_wall_10", 1.9), "render": ("painted_plaster_wall", 2.0, 1.4)}
TILE.update({k: v[1] for k, v in OUT.items()})


def slope(x0, x1, a, b, skin, thick=0.14):
    """One side of a roof, from a = (y, z) at the gutter to b at the ridge."""
    n = math.dist(a, b)
    v = [(x0, a[0], a[1]), (x1, a[0], a[1]), (x1, b[0], b[1]), (x0, b[0], b[1])]
    k, o = TILE[skin], (DICE.random(), DICE.random())
    uv = np.array([(0, 0), ((x1 - x0) / k, 0), ((x1 - x0) / k, n / k), (0, n / k)]) + o
    t = [(0, 1, 2), (0, 2, 3)] if a[1] > b[1] else [(0, 2, 1), (0, 3, 2)]
    emit(v, t, skin, uv[np.array(t)], out=False)
    box(((x0 + x1) / 2, a[0] - thick / 2, a[1]), (x1 - x0, thick, 0.12), "zinc", 0.02)


def pane(x, y, z, w, h, lit, frame_="white"):
    box((x, y, z), (w + 0.16, h + 0.16, 0.1), frame_, 0)
    for k in ((-1, 1) if w > 0.7 else (0,)):
        c = "bulb" if lit else "gloss"
        emit([(x + k * w / 4 - w / 4 * (0.88 if k else 1.76), y - h / 2, z + 0.06), (x + k * w / 4 + w / 4 * (0.88 if k else 1.76), y - h / 2, z + 0.06), (x + k * w / 4 + w / 4 * (0.88 if k else 1.76), y + h / 2, z + 0.06), (x + k * w / 4 - w / 4 * (0.88 if k else 1.76), y + h / 2, z + 0.06)],
             [(0, 1, 2), (0, 2, 3)], c, material="lit" if lit else None, out=False)


def house(x, z, w, eave, ridge, wall, roof, r, night):
    """A terraced house seen from the back, from its gardens."""
    d, y0 = 9.0, -17.0
    on = lambda: night and r.random() < 0.42
    box((x + w / 2, (y0 + eave) / 2, z - d / 2), (w, eave - y0, d), wall, 0)
    for k in (0, 1):                                              # the party walls rise above the tiles
        extrude_side(x + k * w + (0.12 if k == 0 else -0.12), [(z + 0.05, eave), (z - d / 2, ridge + 0.22), (z - d - 0.05, eave)], 0.24, wall)
    slope(x + 0.2, x + w - 0.2, (eave, z + 0.25), (ridge, z - d / 2), roof)
    slope(x + 0.2, x + w - 0.2, (eave, z - d - 0.25), (ridge, z - d / 2), roof)
    a = math.degrees(math.atan2(ridge - eave, d / 2))
    for k in range(r.choice((1, 2, 2))):                          # roof lights
        t, px = r.uniform(0.3, 0.7), x + w * (0.28 + 0.44 * k) + r.uniform(-0.3, 0.3)
        with at(px, eave + (ridge - eave) * t + 0.1, z - d / 2 * t, 0, a - 90 + 0):
            box((0, 0, 0), (0.9, 1.25, 0.12), "steel", 0.01)
            emit([(-0.38, -0.55, 0.065), (0.38, -0.55, 0.065), (0.38, 0.55, 0.065), (-0.38, 0.55, 0.065)], [(0, 1, 2), (0, 2, 3)], "bulb" if on() else "gloss", material="lit" if night and r.random() < 0.2 else None, out=False)
    if r.random() < 0.4:                                          # a dormer
        with at(x + w / 2, eave + 0.2, z - 0.9):
            box((0, 0.8, -1.0), (2.0, 1.6, 2.4), "zinc" if r.random() < 0.5 else "white", 0.02)
            box((0, 1.66, -0.95), (2.3, 0.12, 2.8), "zinc", 0.02)
            pane(0, 0.8, 0.22, 1.5, 1.1, on())
    for k in ((0,) if r.random() < 0.5 else (0, 1)):              # chimneys with their pots
        with at(x + 0.15 + k * (w - 0.3), ridge - 0.4, z - d / 2 + r.uniform(-1.5, 1.5)):
            h = r.uniform(1.3, 2.0)
            box((0, h / 2, 0), (0.55, h, r.uniform(0.9, 1.6)), "red wall", 0)
            box((0, h + 0.05, 0), (0.7, 0.1, 1.5), "grey", 0.02)
            for q in (-0.4, 0.0, 0.4):
                lathe([(0, 0.12), (0.35, 0.1), (0.36, 0.13), (0.42, 0.13)], "terracotta", 10, (0, h + 0.1, q))
    if r.random() < 0.35:                                         # an old television aerial
        with at(x + w * 0.3, ridge, z - d / 2):
            tube([(0, 0, 0), (0, 2.0, 0)], 0.02, "zinc", 5)
            for k in range(7):
                tube([(-0.3, 1.9, -0.6 + 0.2 * k), (0.3, 1.9, -0.6 + 0.2 * k)], 0.008, "zinc", 4)
            tube([(0, 1.9, -0.7), (0, 1.9, 0.7)], 0.012, "zinc", 4)
    n = max(2, round(w / 2.4))
    for j in range(4):
        for i in range(n):
            pane(x + w * (i + 0.5) / n, eave - 1.7 - 3.0 * j, z + 0.03, r.choice((0.95, 1.05)), 1.6, on())
    tube([(x + 0.25, eave - 0.1, z + 0.2), (x + 0.25, y0, z + 0.12)], 0.05, "zinc", 6)


def repeater(x, y, z):
    """What the whole office is about: a pole, a white antenna, a box and a small panel."""
    with at(x, y, z, -14):
        tube([(0, 0, 0), (0, 3.1, 0)], 0.03, "zinc", 10)
        lathe([(0, 0.035), (0.25, 0.035), (0.26, 0.022), (1.5, 0.018), (1.52, 0.008)], "ceramic", 10, (0.0, 3.0, 0))
        box((0.0, 1.75, 0.09), (0.26, 0.34, 0.14), "pale", 0.02)
        with at(0, 2.35, 0.1, 0, -38):
            box((0, 0, 0), (0.62, 0.45, 0.03), "gloss", 0.005)
            box((0, 0, -0.012), (0.66, 0.49, 0.02), "zinc", 0.005)
        tube(curve([(0.03, 3.0, 0.03), (0.07, 2.5, 0.05), (0.05, 1.95, 0.08)], 5), 0.012, "black", 5)
        for k in range(3):
            q = math.radians(120 * k + 40)
            tube([(0, 2.75, 0), (1.5 * math.cos(q), -0.2, 1.5 * math.sin(q))], 0.006, "zinc", 4)


def roofs(night):
    r = random.Random(11)
    for row, (z, low) in enumerate(((-15, -3.3), (-33, -2.4), (-53, -1.7), (-76, -1.2), (-104, -0.6))):
        x = -1.9 * abs(z) - 6
        while x < 1.9 * abs(z) + 6:
            w = r.uniform(5.4, 7.6)
            eave = low + r.uniform(-1.0, 0.7)
            wall, roof = r.choice(("red wall", "red wall", "pale wall", "render", "render")), r.choice(("clay", "clay", "old clay", "slates", "slates"))
            if row < 4:
                house(x, z + r.uniform(-0.4, 0.4), w, eave, eave + r.uniform(2.3, 3.3), wall, roof, r, night)
            else:
                box((x + w / 2, (eave - 14) / 2, z), (w, eave + 14 + r.uniform(0, 3), 9), wall, 0)
            x += w
    for k in range(60):                                           # the far town
        a, far = r.uniform(-1.1, 1.1), r.uniform(150, 420)
        h = r.choice((3, 4, 5, 6, 8, 12)) * r.uniform(0.7, 1.2) * far / 260
        box((far * math.sin(a), h / 2 - 12, -far * math.cos(a)), (r.uniform(10, 34), h + 18, 12), "render", 0)
    with at(38, 0, -96, 12):                                      # a parish church
        box((0, -1, 0), (6, 26, 6), "pale wall", 0)
        loft([[(3.3 * c, 12, 3.3 * s) for c, s in ((1, 1), (-1, 1), (-1, -1), (1, -1))], [(0.05 * c, 25, 0.05 * s) for c, s in ((1, 1), (-1, 1), (-1, -1), (1, -1))]], "slates", crease=10)
        for y in (5.2, 9.6):                                      # the bells behind their louvres, a string of stone above
            for x in (-1.3, 1.3):
                box((x, y, 3.0), (1.1, 2.6, 0.12), "dark", 0)
            box((0, y + 1.9, 0), (6.4, 0.25, 6.4), "pale", 0)
        lathe([(0, 1.15), (0.1, 1.15)], "white", 24, (0, 1.6, 3.0), (0, 0, 1))
        box((14, -5, 0), (24, 16, 9), "pale wall", 0)
        extrude([(2, 3), (26, 3), (26, 3.2), (2, 3.2)], 9, "slates")
    box((0, -17.2, -60), (400, 0.2, 130), "olive", 0)
    # the repeater stands on a flat roof of the first row, in line with the first window
    x, z = VIEW["eye"][0] - math.tan(math.radians(7.6)) * 17.4, VIEW["eye"][2] - 17.4
    box((x + 0.4, -8.6, z - 1.0), (4.6, 16.6, 7.0), "red wall", 0)
    box((x + 0.4, -0.24, z - 1.0), (4.4, 0.08, 6.8), "dark", 0)
    box((x + 0.4, -0.29, z - 1.0), (4.9, 0.12, 7.3), "zinc", 0.03)
    box((x - 1.2, 0.3, z - 0.2), (0.6, 1.1, 1.0), "red wall", 0)
    for q in (-0.25, 0.25):
        lathe([(0, 0.12), (0.35, 0.1), (0.36, 0.13), (0.42, 0.13)], "terracotta", 10, (x - 1.2, 0.85, z - 0.2 + q))
    repeater(x, -0.2, z)


def view(work, mode, wide="2048", samples="96"):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    roofs(mode == "night")
    haze = {"day": (0.62, 0.68, 0.74), "night": (0.024, 0.040, 0.070)}[mode]
    groups = {}
    for (_, kind), parts in PARTS.items():
        groups.setdefault(kind, []).extend(parts)
    for kind, parts in groups.items():
        d = gathered(parts)
        mesh = bpy.data.meshes.new(kind)
        mesh.from_pydata(d["v"].tolist(), [], d["t"].tolist())
        mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", d["uv"].astype(np.float32).ravel())
        if kind in OUT:
            m = bpy.data.materials.new(kind)
            m.use_nodes = True
            t, bsdf = m.node_tree, m.node_tree.nodes["Principled BSDF"]
            for part, data, socket in (("diff", False, "Base Color"), ("rough", True, "Roughness"), ("nor", True, None)):
                n = t.nodes.new("ShaderNodeTexImage")
                n.image = picture(WORK / "raw/t" / OUT[kind][0] / f"{part}.jpg", data)
                if part == "diff":
                    q = t.nodes.new("ShaderNodeGamma")           # the scans of slate and plaster are paler than a wet winter
                    q.inputs[1].default_value = OUT[kind][2] if len(OUT[kind]) > 2 else 1.15
                    t.links.new(n.outputs[0], q.inputs[0])
                    n = q
                if socket:
                    t.links.new(n.outputs[0], bsdf.inputs[socket])
                else:
                    q = t.nodes.new("ShaderNodeNormalMap")
                    t.links.new(n.outputs[0], q.inputs["Color"])
                    t.links.new(q.outputs[0], bsdf.inputs["Normal"])
        elif kind == "lit":
            m = bpy.data.materials.new(kind)
            m.use_nodes = True
            t, bsdf = m.node_tree, m.node_tree.nodes["Principled BSDF"]
            bsdf.inputs["Emission Color"].default_value, bsdf.inputs["Emission Strength"].default_value = (1.0, 0.62, 0.3, 1), 0.7
        else:
            c = mesh.color_attributes.new("tint", "FLOAT_COLOR", "POINT")
            c.data.foreach_set("color", np.c_[d["tint"], np.ones(len(d["v"]))].astype(np.float32).ravel())
            m = material(kind)
        # the air between: the further, the paler
        t = m.node_tree
        out, cam, k, mix, e = t.nodes["Material Output"], t.nodes.new("ShaderNodeCameraData"), t.nodes.new("ShaderNodeMath"), t.nodes.new("ShaderNodeMixShader"), t.nodes.new("ShaderNodeEmission")
        k.operation, k.inputs[0].default_value = "POWER", math.exp(-1 / 260)
        e.inputs[0].default_value = (*haze, 1)
        t.links.new(cam.outputs["View Distance"], k.inputs[1])
        t.links.new(k.outputs[0], mix.inputs[0])
        t.links.new(e.outputs[0], mix.inputs[1])
        t.links.new(t.nodes["Principled BSDF"].outputs[0], mix.inputs[2])
        t.links.new(mix.outputs[0], out.inputs[0])
        mesh.materials.append(m)
        bpy.context.scene.collection.objects.link(bpy.data.objects.new(kind, mesh))
    world(mode)
    if mode == "day":                                            # outside, the sun is behind the houses: the sky lights us
        bpy.data.objects["sun"].data.energy = 5.0
    d = bpy.data.cameras.new("view")
    d.type, d.panorama_type = "PANO", "EQUIRECTANGULAR"
    d.longitude_min, d.longitude_max = math.radians(-VIEW["wide"]), math.radians(VIEW["wide"])
    d.latitude_min, d.latitude_max, d.clip_end = math.radians(VIEW["low"]), math.radians(VIEW["high"]), 2000
    ob = bpy.data.objects.new("view", d)
    ob.matrix_world = looking(VIEW["eye"], Vector(VIEW["eye"]) + Vector((0, 0, -1)))
    bpy.context.scene.collection.objects.link(ob)
    bpy.context.scene.camera = ob
    s = cycles(int(samples), int(wide), int(int(wide) * VIEW["size"][1] / VIEW["size"][0]), 5)
    s.render.image_settings.file_format, s.render.image_settings.color_depth = "OPEN_EXR", "16"
    s.render.filepath = str(work / f"view-{mode}.exr")
    bpy.ops.render.render(write_still=True)


# ---------------------------------------------------------------- the file that is shipped
def encoded(work, name, gain):
    """Light as an sRGB picture: value = decoded pixel x gain."""
    im = picture(work / f"{name}.exr", True)
    w, h = im.size
    a = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(a)
    a = np.clip(a.reshape(h, w, 4)[::-1, :, :3] / gain, 0, 1)
    a = np.where(a <= 0.0031308, a * 12.92, 1.055 * a ** (1 / 2.4) - 0.055)
    r = np.random.default_rng(0).uniform(-0.5, 0.5, a.shape)
    (work / f"{name}.ppm").write_bytes(b"P6 %d %d 255\n" % (w, h) + np.clip(a * 255 + 0.5 + r * 0.6, 0, 255).astype(np.uint8).tobytes())


GAINS = {"light-day": 6.0, "light-night": 6.0, "env-day": 8.0, "env-night": 3.0, "view-day": 4.0, "view-night": 2.2}


def mesh(work):
    """room.blend -> office-room-1.bin: a GLB without pictures, its numbers on 8 and 16 bits, deflated."""
    import struct
    import zlib
    opened(work)
    chunks, views, accessors, meshes, nodes, materials, order = [], [], [], [], [], [], {}
    scene = bpy.context.scene

    def put(a, target, stride=None, **about):
        body = a.tobytes()
        views.append({"buffer": 0, "byteOffset": sum(map(len, chunks)), "byteLength": len(body), "target": target, **({"byteStride": stride} if stride else {})})
        chunks.append(body + b"\0" * (-len(body) % 4))
        accessors.append({"bufferView": len(views) - 1, "count": len(a), **about})
        return len(accessors) - 1

    def matter(kind, repeat):
        if kind not in order:
            order[kind] = len(materials)
            e = {"repeat": repeat, **MATTER[kind][1]}
            materials.append({"name": kind, "pbrMetallicRoughness": MATTER[kind][0], **MATTER[kind][2], "extras": e})
        return order[kind]

    def primitive(d, kind, pivot, node):
        inv = np.array(pivot.inverted())
        v = d["v"] @ inv[:3, :3].T + inv[:3, 3]
        n = d["n"] @ inv[:3, :3].T
        lo, hi = v.min(0), v.max(0)
        mid, half = (lo + hi) / 2, max((hi - lo).max() / 2, 1e-4)
        repeat = 1
        uv = np.c_[d["uv"][:, 0], 1 - d["uv"][:, 1]]
        if kind in TILE:
            repeat = {"floor": 8, "brick": 16, "wood": 8, "cloth": 16}[kind]
            uv = uv - np.floor(uv.min(0))
            assert uv.max() <= repeat, (kind, uv.max())
        cols = [np.round((v - mid) / half * 32767).astype(np.int16), np.round(n * 127).astype(np.int8), np.round(np.clip(uv / repeat, 0, 1) * 65535).astype(np.uint16)]
        names = ["POSITION", "NORMAL", "TEXCOORD_0"]
        if d["light"] is not None:
            cols.append(np.round(np.clip(np.c_[d["light"][:, 0], 1 - d["light"][:, 1]], 0, 1) * 65535).astype(np.uint16))
            names.append("TEXCOORD_1")
        if kind in ("floor", "brick", "wood", "cloth"):
            cols.append(np.round(np.clip(d["tint"], 0, 1) * 255).astype(np.uint8))
            names.append("COLOR_0")
        key = np.concatenate([c.astype(np.int32) for c in cols], 1)
        _, first, same = np.unique(key, axis=0, return_index=True, return_inverse=True)
        same = same.reshape(-1)
        rank = np.argsort(np.argsort(first))                         # keep the order in which they are drawn
        first, index = np.sort(first), rank[same]
        attributes = {}
        for name, c in zip(names, cols):
            c = c[first]
            pad = -c.shape[1] * c.itemsize % 4 // c.itemsize
            full = np.c_[c, np.zeros((len(c), pad), c.dtype)] if pad else c
            kind_ = {"b": 5120, "B": 5121, "h": 5122, "H": 5123}[c.dtype.char]
            about = {"componentType": kind_, "normalized": True, "type": f"VEC{c.shape[1]}"}
            if name == "POSITION":
                about |= {"min": c.min(0).tolist(), "max": c.max(0).tolist()}
            attributes[name] = put(full, 34962, full.shape[1] * full.itemsize, **about)
        index = index.astype(np.uint16 if len(first) < 65535 else np.uint32)
        at_ = put(index, 34963, None, componentType=5123 if index.dtype == np.uint16 else 5125, type="SCALAR")
        meshes.append({"name": node, "primitives": [{"attributes": attributes, "indices": at_, "material": matter(kind, repeat)}]})
        return {"mesh": len(meshes) - 1, "translation": mid.tolist(), "scale": [float(half)] * 3}, len(first), len(index) // 3

    def turned(m):
        q = m.to_quaternion()
        return {"translation": [round(x, 5) for x in m.translation], "rotation": [round(x, 6) for x in (q.x, q.y, q.z, q.w)]}

    pivots = {k: Matrix(m) for k, m in json.loads(scene["pivots"]).items()}
    total = [0, 0]
    pieces = []
    for name in ("room", "rest"):
        ob = bpy.data.objects[name]
        me = ob.data
        nt = len(me.polygons)
        co, li, uv = np.empty(len(me.vertices) * 3, np.float32), np.empty(nt * 3, np.int32), np.empty(nt * 6, np.float32)
        me.vertices.foreach_get("co", co)
        me.loops.foreach_get("vertex_index", li)
        me.uv_layers["UVMap"].data.foreach_get("uv", uv)
        nor, tint, node = np.empty(nt * 9, np.float32), np.empty(len(me.vertices) * 4, np.float32), np.empty(nt, np.int32)
        me.corner_normals.foreach_get("vector", nor)
        me.color_attributes["tint"].data.foreach_get("color", tint)
        me.attributes["node"].data.foreach_get("value", node)
        lit = None
        if name == "room":
            lit = np.empty(nt * 6, np.float32)
            me.uv_layers["light"].data.foreach_get("uv", lit)
            lit = lit.reshape(-1, 2).astype(float)
        co, nor, tint, uv = co.reshape(-1, 3).astype(float)[li], nor.reshape(-1, 3).astype(float), tint.reshape(-1, 4).astype(float)[li, :3], uv.reshape(-1, 2).astype(float)
        for i, (owner_, kind) in enumerate(json.loads(ob["keys"])):
            c = np.repeat(node == i, 3)
            pieces.append((owner_, kind, {"v": co[c], "n": nor[c], "uv": uv[c], "tint": tint[c], "light": None if lit is None else lit[c]}))
    v, t, uv = dome()
    n = VIEW["eye"] - v
    pieces.append(("room", "view", {"v": v[t].reshape(-1, 3), "n": (n / np.linalg.norm(n, axis=1, keepdims=True))[t].reshape(-1, 3), "uv": uv.reshape(-1, 2), "tint": np.ones((t.size, 3)), "light": None}))
    for owner_, kind, d in pieces:
        pivot = pivots.get(owner_, Matrix())
        mine, nv, nt = primitive(d, kind, pivot, kind if owner_ == "room" else owner_)
        total[0] += nv
        total[1] += nt
        print(f"{owner_}/{kind}: {nt} triangles, {nv} vertices")
        if owner_ == "room":
            nodes.append({"name": kind, **mine})
        else:
            nodes.append({"name": f"{owner_}.mesh", **mine})
            nodes.append({"name": owner_, **turned(pivot), "children": [len(nodes) - 1]})
    for name, (m, extras) in json.loads(scene["anchors"]).items():
        nodes.append({"name": name, **turned(Matrix(m)), **({"extras": extras} if extras else {})})
    held = {c for n in nodes for c in n.get("children", ())}
    about = {"light": {k: {"gain": GAINS[f"light-{k}"]} for k in ("day", "night")}, "env": {k: {"gain": GAINS[f"env-{k}"]} for k in ("day", "night")}, "view": {k: {"gain": GAINS[f"view-{k}"]} for k in ("day", "night")},
             "sun": {k: {"towards": [round(x, 3) for x in Vector(s["towards"]).normalized()], "strength": s["strength"], "colour": s["colour"]} for k, s in SUN.items()}, "middle": LAYOUT["middle"]}
    head = {"asset": {"version": "2.0", "generator": "scripts/blender/office/room.py"}, "extensionsUsed": ["KHR_mesh_quantization"], "extensionsRequired": ["KHR_mesh_quantization"], "scene": 0,
            "scenes": [{"nodes": [i for i in range(len(nodes)) if i not in held], "extras": about}], "nodes": nodes, "meshes": meshes, "materials": materials, "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": sum(map(len, chunks))}]}
    j = json.dumps(head, separators=(",", ":")).encode()
    j += b" " * (-len(j) % 4)
    b = b"".join(chunks)
    glb = struct.pack("<4sII", b"glTF", 2, 28 + len(j) + len(b)) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", len(b), b"BIN\0") + b
    (work / "office-room-1.bin").write_bytes(zlib.compress(glb, 9))
    for name, gain in GAINS.items():
        if (work / f"{name}.exr").exists():
            encoded(work, name, gain)
    print(f"{total[1]} triangles, {total[0]} vertices, {len(meshes)} meshes, {len(glb)} bytes, {len(zlib.compress(glb, 9))} deflated", flush=True)


#  what a material is without its pictures, which pictures it takes (`map`: colour, `orm`: roughness in green and metal in blue), how glTF should draw it
PLAIN = {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0}
MATTER = {
    "floor": (PLAIN | {"roughnessFactor": 0.15}, {"map": "room-floor", "normal": "room-floor-n", "light": True}, {}),
    "brick": (PLAIN | {"roughnessFactor": 0.88}, {"map": "room-brick", "normal": "room-brick-n", "light": True}, {}),
    "wood": (PLAIN | {"roughnessFactor": 0.5}, {"map": "room-wood", "light": True}, {}),
    "cloth": (PLAIN | {"roughnessFactor": 0.95}, {"map": "room-cloth", "normal": "room-cloth-n", "light": True}, {}),
    "props": ({"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 1, "roughnessFactor": 1}, {"map": "room-props", "orm": "room-props-orm", "light": True}, {}),
    "leaves": (PLAIN | {"roughnessFactor": 0.55}, {"map": "room-props", "light": True}, {"doubleSided": True}),
    "glass": ({"baseColorFactor": [0.9, 0.95, 0.95, 0.06], "metallicFactor": 0, "roughnessFactor": 0.02}, {}, {"alphaMode": "BLEND"}),
    "lamp": ({"baseColorFactor": [1, 0.95, 0.86, 1], "metallicFactor": 0, "roughnessFactor": 0.4}, {}, {}),
    "screen": ({"baseColorFactor": [0.01, 0.012, 0.014, 1], "metallicFactor": 0, "roughnessFactor": 0.15}, {}, {}),
    "view": (PLAIN | {"roughnessFactor": 1}, {"view": True}, {}),
}
PICTURES = {"room-floor": ("tex/floor.png", 74), "room-floor-n": ("tex/floor-n.png", 70), "room-brick": ("tex/brick.png", 70), "room-brick-n": ("tex/brick-n.png", 68), "room-wood": ("tex/wood.png", 66),
            "room-cloth": ("tex/cloth.png", 60), "room-cloth-n": ("tex/cloth-n.png", 60), "room-props": ("tex/props.png", 80), "room-props-orm": ("tex/props-orm.png", 60, "-resize", "1024x1024"),
            "room-day": ("light-day.ppm", 80), "room-night": ("light-night.ppm", 80), "env-day": ("env-day.ppm", 82), "env-night": ("env-night.ppm", 82), "view-day": ("view-day.ppm", 78), "view-night": ("view-night.ppm", 78)}


def ship(work, out=str(VENDOR)):
    out, total = Path(out), 0
    out.mkdir(parents=True, exist_ok=True)
    (out / "office-room-1.bin").write_bytes((work / "office-room-1.bin").read_bytes())
    for name, (file, quality, *more) in PICTURES.items():
        if (work / file).exists():
            magick(work / file, *more, "-quality", quality, "-define", "webp:method=6", "-define", "webp:use-sharp-yuv=true", out / f"office-{name}-1.webp")
    for f in sorted([*out.glob("office-room-*"), *out.glob("office-env-*"), *out.glob("office-view-*")]):
        total += f.stat().st_size
        print(f"{f.stat().st_size:9d} {f.name}")
    print(f"{total:9d} in all")
    if total > 3_600_000:
        sys.exit("too heavy: 3.6 MB at most")


# ---------------------------------------------------------------- what was shipped, read back without Blender
def read_glb(path):
    """Nodes with their world matrices, and every triangle in metres."""
    import struct
    import zlib
    b = zlib.decompress(path.read_bytes())
    n = struct.unpack_from("<I", b, 12)[0]
    g, body = json.loads(b[20:20 + n]), b[28 + n:]

    def read(i):
        a = g["accessors"][i]
        v = g["bufferViews"][a["bufferView"]]
        code, size = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4)}[a["componentType"]]
        k = 1 if a["type"] == "SCALAR" else int(a["type"][3])
        step = v.get("byteStride", k * size)
        return [struct.unpack_from(f"<{k}{code}", body, v["byteOffset"] + step * j) for j in range(a["count"])]

    def turn(q, p):
        x, y, z, w = q
        t = [2 * (y * p[2] - z * p[1]), 2 * (z * p[0] - x * p[2]), 2 * (x * p[1] - y * p[0])]
        return [p[0] + w * t[0] + y * t[2] - z * t[1], p[1] + w * t[1] + z * t[0] - x * t[2], p[2] + w * t[2] + x * t[1] - y * t[0]]

    nodes, tris = {}, []

    def walk(i, chain):
        node = g["nodes"][i]
        chain = [node, *chain]

        def place(p):
            for q in chain:
                s, t = q.get("scale", (1, 1, 1)), q.get("translation", (0, 0, 0))
                p = turn(q.get("rotation", (0, 0, 0, 1)), [p[k] * s[k] for k in range(3)])
                p = [p[k] + t[k] for k in range(3)]
            return p
        nodes[node["name"]] = {"at": place((0, 0, 0)), "ahead": [a - b for a, b in zip(place((0, 0, 1)), place((0, 0, 0)))], "place": place, "extras": node.get("extras", {})}
        if "mesh" in node:
            for q in g["meshes"][node["mesh"]]["primitives"]:
                pts = [place([c / 32767 for c in p]) for p in read(q["attributes"]["POSITION"])]
                index = [p[0] for p in read(q["indices"])]
                tris.append((node["name"], g["materials"][q["material"]]["name"], pts, index))
        for c in node.get("children", ()):
            walk(c, chain)
    for i in g["scenes"][0]["nodes"]:
        walk(i, [])
    return g, nodes, tris


def check(_=None, folder=str(VENDOR)):
    """Every name of the contract; every walk free for a person 0.6 m wide; knees, hands and faces free."""
    folder, wrong = Path(folder), []
    g, nodes, tris = read_glb(folder / "office-room-1.bin")
    spots = ["mailbox.in", "stand.mailbox", "mailbox.out", "stand.out", "tray.owner", "stand.owner", "perch", "cam.home", "cam.mailbox", "door", "flap.in", "flap.out", "clock.hour", "clock.minute"]
    names = spots + [f"{k}.{a}" for a in AGENTS for k in ("seat", "stand", "letter", "screen", "visit", "perch", "cam", "chair", "lamp")] + [f"way.{n}" for n in LAYOUT["way"]]
    wrong += [f"missing node {n}" for n in names if n not in nodes]
    count = sum(len(i) // 3 for _, _, _, i in tris)
    print(f"{count} triangles, {len(tris)} meshes, {len(nodes)} nodes")
    if count > 260_000 or len(tris) > 45:
        wrong.append(f"{count} triangles, {len(tris)} draw calls")

    #  furniture between the ankles and the head of someone who walks, on a floor cut in squares of 4 cm
    step, full = 0.04, set()
    for name, kind, pts, index in tris:
        if kind in ("glass", "view") or name.startswith("chair."):
            continue
        for k in range(0, len(index), 3):
            q = [pts[i] for i in index[k:k + 3]]
            if max(p[1] for p in q) < 0.06 or min(p[1] for p in q) > 1.85:
                continue
            n = max(1, math.ceil(max(math.dist(q[a], q[b]) for a, b in ((0, 1), (1, 2), (0, 2))) / step))
            for i in range(n + 1):
                for j in range(n + 1 - i):
                    p = [(q[0][c] * (n - i - j) + q[1][c] * i + q[2][c] * j) / n for c in range(3)]
                    if 0.06 <= p[1] <= 1.85:
                        full.add((round(p[0] / step), round(p[2] / step)))
    chairs = [nodes[f"seat.{a}"]["at"] for a in AGENTS]

    def room_at(x, z, own=None):
        r = 9
        near = min((math.hypot(x - (a + x0) * step, z - (b + z0) * step) for x0 in (round(x / step),) for z0 in (round(z / step),) for a in range(-r, r + 1) for b in range(-r, r + 1) if (a + x0, b + z0) in full), default=1.0)
        return min(near, *(math.hypot(x - c[0], z - c[2]) - 0.32 for c in chairs if c is not own))

    def walk(a, b, limit, own=None):
        (xa, _, za), (xb, _, zb) = nodes[a]["at"], nodes[b]["at"]
        n = max(1, round(math.dist((xa, za), (xb, zb)) / 0.05))
        least = min(room_at(xa + (xb - xa) * i / n, za + (zb - za) * i / n, own) for i in range(n + 1))
        print(f"  {a:14s} -> {b:14s} {least:.2f} m free")
        if least < limit:
            wrong.append(f"{a} -> {b}: {least:.2f} m free, {limit} needed")
    for n in LAYOUT["way"]:
        for m in nodes[f"way.{n}"]["extras"]["to"]:
            if int(n) < m:
                walk(f"way.{n}", f"way.{m}", 0.3)
    for name in ["stand.mailbox", "stand.out", "stand.owner"] + [f"{k}.{a}" for a in AGENTS for k in ("stand", "visit")]:
        kind, who = name.split(".")
        walk(name, f"way.{nodes[name]['extras']['way']}", 0.22 if kind == "stand" else 0.28, nodes[f"seat.{who}"]["at"] if who in AGENTS else None)

    #  knees under the desk, hands over it, the letter on it
    for a in AGENTS:
        s = nodes[f"seat.{a}"]
        ahead = s["ahead"]
        inside = {"knees": 0, "hands": 0, "letter": 0}
        for name, kind, pts, index in tris:
            if name.startswith("chair."):
                continue
            for p in pts:
                dx, dz = p[0] - s["at"][0], p[2] - s["at"][2]
                x, z = dx * ahead[2] - dz * ahead[0], dx * ahead[0] + dz * ahead[2]
                inside["knees"] += abs(x) < 0.24 and 0.05 < p[1] < 0.655 and 0.2 < z < 0.72
                inside["hands"] += abs(x) < 0.24 and 0.785 < p[1] < 1.0 and 0.2 < z < 0.52
                inside["letter"] += abs(x - 0.27) < 0.1 and 0.76 < p[1] < 1.0 and abs(z - 0.42) < 0.14
        wrong += [f"{a}: something where the {k} go" for k, n in inside.items() if n]

    #  from the first camera, five faces
    def hit(o, q, a, b, c):
        d = [q[k] - o[k] for k in range(3)]
        e, f = [b[k] - a[k] for k in range(3)], [c[k] - a[k] for k in range(3)]
        cross = lambda u, v: (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        dot = lambda u, v: sum(x * y for x, y in zip(u, v))
        h = cross(d, f)
        det = dot(e, h)
        if abs(det) < 1e-12:
            return False
        s = [o[k] - a[k] for k in range(3)]
        u = dot(s, h) / det
        w = cross(s, e)
        v = dot(d, w) / det
        return 0 <= u <= 1 and v >= 0 and u + v <= 1 and 0 < dot(f, w) / det < 1
    for cam in ("home", *AGENTS):
        eye = nodes[f"cam.{cam}"]["at"]
        for a in AGENTS if cam == "home" else (cam,):
            spots_ = [nodes[f"seat.{a}"]["place"]((x, y, 0.08)) for x, y in ((0, 1.22), (-0.07, 1.22), (0.07, 1.22), (0, 1.12), (0, 1.32))]
            hidden = 0
            for p in spots_:
                for name, kind, pts, index in tris:
                    if kind in ("glass", "view") or name.startswith("chair."):
                        continue
                    if any(hit(eye, p, pts[index[k]], pts[index[k + 1]], pts[index[k + 2]]) for k in range(0, len(index), 3)):
                        hidden += 1
                        break
            print(f"  cam.{cam} sees {5 - hidden} of 5 points of the face of {a}")
            if hidden:
                wrong.append(f"cam.{cam}: {hidden} of 5 points of the face of {a} are hidden")
    weight = sum(f.stat().st_size for p in ("office-room-*", "office-env-*", "office-view-*") for f in folder.glob(p))
    print(f"{weight} bytes in all")
    if weight > 3_600_000:
        wrong.append(f"{weight} bytes")
    if wrong:
        sys.exit("\n".join(wrong))
    print("all is in its place")


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    step, work = args[0], Path(args[1]).resolve() if len(args) > 1 else None
    WORK = work
    {"fetch": fetch, "print": printed, "build": build, "look": look, "view": view, "bake": bake, "env": env, "mesh": mesh, "ship": ship, "check": check}[step](work, *args[2:])
