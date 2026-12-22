"""Draw the still part of the social preview (meshinsight/preview.py): web/preview.png (map, brand) and the letters it
writes with (web/preview-glyphs.png and .json). Needs Chromium and ImageMagick; run it after a change of brand or font:

    python3 scripts/build_preview.py
"""
import base64
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from meshinsight.belgium import leaves, outline  # noqa: E402
from meshinsight.preview import HEIGHT, WIDTH, place, read_png, write_png  # noqa: E402
from meshinsight.render import WEB  # noqa: E402

LETTERS = "".join(map(chr, [*range(32, 127), *range(0xC0, 0x180)])) + "°€·–—‘’“”…"
FACE = ("@font-face{font-family:Chirp;src:url(data:font/woff2;base64,%s);font-weight:100 900;font-stretch:62%% 125%%}"
        % base64.b64encode((WEB / "vendor/archivo.woff2").read_bytes()).decode())


def chromium(page, *flags):
    return subprocess.run(["chromium", "--headless=new", "--no-sandbox", "--hide-scrollbars", "--force-device-scale-factor=1",
                           "--virtual-time-budget=3000", *flags, page.as_uri()], check=True, capture_output=True, text=True).stdout


def shot(html, name, size, colours, folder):
    page, raw, flat = folder / "p.html", folder / "raw.png", folder / "flat.png"
    page.write_text(html, encoding="utf-8")
    chromium(page, f"--screenshot={raw}", f"--window-size={size[0]},{size[1]}")
    crop = ["magick", raw, "-crop", f"{size[0]}x{size[1]}+0+0", "+repage", "-alpha", "off"]
    if colours is None:         # letters: 16 greys, straight from the raw pixels
        pixels = subprocess.run([*crop, "-colorspace", "gray", "-posterize", "16", "-depth", "8", "gray:-"], check=True, capture_output=True).stdout
        (WEB / name).write_bytes(write_png(*size, pixels, 0))
        return
    subprocess.run([*crop, "-dither", "None", "-colors", str(colours), "-depth", "8", "-define", "png:compression-filter=0",
                    "-define", "png:color-type=3", "-define", "png:bit-depth=8", flat], check=True)
    width, height, pixels, palette = read_png(flat)
    (WEB / name).write_bytes(write_png(width, height, pixels, 3, palette))


def path(code):
    return " ".join("M" + "L".join("%.1f %.1f" % place(*p) for p in ring) + "Z" for ring in outline(code, .5))


with tempfile.TemporaryDirectory(dir=Path.home()) as temp:
    folder = Path(temp)
    provinces = "".join(f'<path d="{path(code)}"/>' for code in leaves("be"))
    shot(f"""<!doctype html><meta charset=utf-8><style>{FACE}body{{margin:0;background:#16191b}}</style>
<svg width="{WIDTH}" height="{HEIGHT}" xmlns="http://www.w3.org/2000/svg">
<g fill="#262c30" stroke="#6f7a81" stroke-width="5" stroke-linejoin="round" fill-rule="evenodd">{provinces}</g>
<g fill="#262c30" stroke="#424b51" stroke-width="1.4" stroke-linejoin="round" fill-rule="evenodd">{provinces}</g>
<rect width="{WIDTH}" height="0"/><g transform="translate(56 52)"><rect width="64" height="64" rx="12" fill="#000"/>
<clipPath id="b"><rect x="13" y="13" width="38" height="38"/></clipPath><path clip-path="url(#b)" d="M7 42 39 10M29 58 61 26" fill="none" stroke="#fdda24" stroke-width="8"/>
<text x="82" y="45" fill="#fff" style="font:800 36px Chirp;font-stretch:125%;letter-spacing:-.7px">BeMeshLink</text></g></svg>""",
         "preview.png", (WIDTH, HEIGHT), 48, folder)

    sheet = """<!doctype html><meta charset=utf-8><style>%s body{margin:0;background:#000;color:#000}canvas{display:block}</style>
<canvas id=c width=1200 height=HIGH></canvas><script type="text/plain" id=o></script><script>
document.fonts.load("750 41px Chirp").then(() => { const c = document.getElementById("c"), g = c.getContext("2d"), glyphs = {};
  g.fontStretch = "semi-expanded"; g.font = "750 41px Chirp"; g.fillStyle = "#fff"; let x = 0, y = 0;
  for (const s of %s) { const a = g.measureText(s).width, w = Math.ceil(a) + 16; if (x + w > 1200) { x = 0; y += 52; }
    g.fillText(s, x + 8, y + 39); glyphs[s] = [x + 7, y, Math.ceil(a) + 2, Math.round(a * 10) / 10]; x += w; }
  document.getElementById("o").textContent = JSON.stringify({height: 52, rows: y + 52, glyphs}); });</script>""" % (FACE, json.dumps(LETTERS))
    page = folder / "g.html"
    page.write_text(sheet.replace("HIGH", "2000"), encoding="utf-8")
    said = json.loads(re.search(r'id="o">(\{.*?\})</script>', chromium(page, "--dump-dom"))[1].replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&"))
    rows = said.pop("rows")
    shot(sheet.replace("HIGH", str(rows)), "preview-glyphs.png", (1200, rows), None, folder)
    (WEB / "preview-glyphs.json").write_text(json.dumps(said, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
for name in ("preview.png", "preview-glyphs.png", "preview-glyphs.json"):
    print(name, (WEB / name).stat().st_size)
