"""The picture a chat or a social network shows for a shared link (pages.py): a PNG of 1200 x 630 drawn with the
standard library. Belgium, every repeater in its state, the repeater of the page on the brand's yellow, then its name
and its state in words. The drawing lies on web/preview.png (map and brand) and takes its letters from
web/preview-glyphs.png, both made by scripts/build_preview.py."""
from __future__ import annotations

import json
import math
import struct
import zlib
from functools import lru_cache

from .render import WEB

WIDTH, HEIGHT = 1200, 630
INK, MUTE, SUN = (243, 245, 245), (177, 187, 192), (253, 218, 36)
COLOURS = {      # theme.css, dark
    "good": (79, 209, 165), "warning": (255, 224, 122), "serious": (251, 154, 75), "critical": (255, 77, 85), "idle": (177, 187, 192), "retired": (128, 139, 146)}
ON_SUN = {       # theme.css, light: the same states under the yellow
    "good": (0, 107, 79), "warning": (120, 86, 0), "serious": (173, 66, 8), "critical": (152, 0, 32), "idle": (61, 70, 76), "retired": (61, 70, 76)}
LEFT, COLUMN, LINE = 56, 470, 52


def place(lat, lon) -> tuple[float, float]:
    """Pixels of a point; the script that draws the map uses it too."""
    return 520 + (lon - 2.5414) * math.cos(math.radians(50.5)) * 262, 52 + (51.5041 - lat) * 262


def read_png(path) -> tuple[int, int, bytes, bytes]:
    """(width, height, pixels, palette) of one of our own PNGs: 8 bits a pixel, no row filter."""
    data, at, body, palette, size = path.read_bytes(), 8, b"", b"", (0, 0)
    while at < len(data):
        length, kind = struct.unpack(">I4s", data[at:at + 8])
        chunk, at = data[at + 8:at + 8 + length], at + 12 + length
        if kind == b"IHDR":
            size = struct.unpack(">II", chunk[:8])
        elif kind == b"PLTE":
            palette = chunk
        elif kind == b"IDAT":
            body += chunk
    raw, step = zlib.decompress(body), size[0] + 1
    return *size, b"".join(raw[y * step + 1:(y + 1) * step] for y in range(size[1])), palette


def write_png(width, height, pixels, kind=2, palette=b"") -> bytes:
    """``kind``: 2 for RGB, 3 for a palette, 0 for grey."""
    step = width * (3 if kind == 2 else 1)
    chunk = lambda name, body: struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))
    raw = b"".join(b"\0" + pixels[y * step:(y + 1) * step] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, kind, 0, 0, 0))
            + (chunk(b"PLTE", palette) if palette else b"") + chunk(b"IDAT", zlib.compress(raw, 9 if kind != 2 else 6)) + chunk(b"IEND", b""))


@lru_cache(maxsize=1)
def _base() -> bytes:
    _w, _h, pixels, palette = read_png(WEB / "preview.png")
    out = bytearray(len(pixels) * 3)
    for channel in range(3):
        out[channel::3] = pixels.translate(palette[channel::3].ljust(256, b"\0"))
    return bytes(out)


@lru_cache(maxsize=1)
def _glyphs():
    width, _h, pixels, _palette = read_png(WEB / "preview-glyphs.png")
    return width, pixels, json.loads((WEB / "preview-glyphs.json").read_text(encoding="utf-8"))


INSIDE = {       # the shapes of lib/status.ts, in a box of 16
    "circle": lambda x, y: math.hypot(x - 8, y - 8) <= 5.6,
    "disc": lambda x, y: math.hypot(x - 8, y - 8) <= 8,
    "diamond": lambda x, y: 3.4 <= abs(x - 8) + abs(y - 8) <= 6.2,
    "tri": lambda x, y: 3 <= y <= 14 and abs(x - 8) <= (14 - y) * .62,
    "cross": lambda x, y: max(abs(x - 8), abs(y - 8)) <= 5.4 and min(abs(x - y), abs(x + y - 16)) <= 2.1,
    "ring": lambda x, y: 3.6 <= math.hypot(x - 8, y - 8) <= 5.2,
    "small": lambda x, y: math.hypot(x - 8, y - 8) <= 2.8,
}


@lru_cache(maxsize=64)
def _mask(shape, size) -> list[tuple[int, int, float]]:
    """(dx, dy, share covered) of every pixel the shape touches, in a box of ``size`` pixels."""
    inside, out = INSIDE[shape], []
    for y in range(size):
        for x in range(size):
            hit = sum(inside((x + i / 4 + .125) * 16 / size, (y + j / 4 + .125) * 16 / size) for i in range(4) for j in range(4))
            if hit:
                out.append((x, y, hit / 16))
    return out


def _dot(image, x, y, r, g, b, share):
    if 0 <= x < WIDTH and 0 <= y < HEIGHT:
        at = (y * WIDTH + x) * 3
        for k, value in enumerate((r, g, b)):
            image[at + k] += round((value - image[at + k]) * share)


def _shape(image, shape, colour, cx, cy, size):
    left, top = round(cx - size / 2), round(cy - size / 2)
    for dx, dy, share in _mask(shape, size):
        _dot(image, left + dx, top + dy, *colour, share)


def lines(text, room=COLUMN, most=3) -> list[str]:
    """``text`` on up to ``most`` lines, cut where a word ends or, for a long name, anywhere; "…" for what is left."""
    known = _glyphs()[2]["glyphs"]
    wide = lambda s: sum(known[c][3] for c in s)
    left, out = " ".join("".join(c if c in known else " " if c.isspace() else "" for c in text).split()), []
    while left and len(out) < most:
        n = len(left)
        while wide(left[:n]) > room:
            n -= 1
        if n < len(left):
            cut = max(left.rfind(" ", 0, n + 1), left.rfind("(", 1, n), *(left.rfind(c, 0, n) + 1 for c in "-_"))
            n = cut if cut > n // 3 else n
        out.append(left[:n].strip())
        left = left[n:].strip()
    if left:
        last = out[-1]
        while wide(last + "…") > room:
            last = last[:-1]
        out[-1] = last + "…"
    return out


def _write(image, text, x, y, colour):
    width, pixels, sheet = _glyphs()
    for c in text:
        gx, gy, gw, advance = sheet["glyphs"][c]
        for dy in range(sheet["height"]):
            row = pixels[(gy + dy) * width + gx:(gy + dy) * width + gx + gw]
            if any(row):
                for dx, value in enumerate(row):
                    if value:
                        _dot(image, round(x) + dx, y + dy, *colour, value / 255)
        x += advance


def draw(nodes, title, state, said, facts="", target=None) -> bytes:
    """``nodes``: [(lat, lon, colour, shape, failing)]; ``state``: (colour, shape); ``target``: (lat, lon) of the page's repeater."""
    image = bytearray(_base())
    for lat, lon, colour, shape, failing in sorted(nodes, key=lambda n: n[4]):
        _shape(image, shape if failing else "circle", COLOURS[colour], *place(lat, lon), 19 if failing else 11)
    if target:
        x, y = place(*target)
        _shape(image, "disc", (0, 0, 0), x, y, 66)
        _shape(image, "disc", SUN, x, y, 58)
        _shape(image, state[1], ON_SUN[state[0]], x, y, 42)
    y = 176
    for line in lines(title):
        _write(image, line, LEFT, y, INK)
        y += LINE
    y += 26
    _shape(image, state[1], COLOURS[state[0]], LEFT + 20, y + 25, 44)
    for line in lines(said, COLUMN - 56):
        _write(image, line, LEFT + 56, y, COLOURS[state[0]])
        y += LINE
    for line in lines(facts, COLUMN - 56, 2):
        _write(image, line, LEFT + 56, y, MUTE)
        y += LINE
    return write_png(WIDTH, HEIGHT, bytes(image))
