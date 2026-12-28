"""Remove the metadata of a JPEG, PNG or WebP image without touching its pixels, standard library only.

A list of what may stay, never of what must go: the file is written again from the blocks a browser needs to
draw it, and anything else (EXIF with its GPS position and thumbnail, XMP, IPTC, comments, maker notes, second
images, a video or an old version of the picture after its end) is left behind because nothing copies it. Two blocks
are made anew rather than copied: the EXIF orientation, alone in an EXIF block of its own, so that a photo keeps its
way up, and the colour profile, cut down to its colour tables. What cannot be read to the end is refused.
"""
from __future__ import annotations

import re
import struct
import zlib

MAX_PIXELS = 110_000_000      # the 108 Mpx of a phone, still opened by one: a small file can announce a gigantic picture
MAX_ICC = 4 << 20
TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


class Refused(ValueError):
    """Not an image this module can clean."""


def clean(data: bytes, pixels=MAX_PIXELS) -> tuple[str, bytes]:
    """(media type, the same picture without its metadata). The type comes from the content alone. ``pixels``: the most a JPEG may have."""
    try:
        if data[:3] == b"\xff\xd8\xff":
            return "image/jpeg", _jpeg(data, pixels)
        if data[:8] == PNG:
            return "image/png", _png(data)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp", _webp(data)
    except (struct.error, IndexError) as exc:
        raise Refused("truncated image") from exc
    raise Refused("not a JPEG, PNG or WebP image")


def _check_size(width, height, pixels=MAX_PIXELS):
    if not 0 < width * height <= pixels:
        raise Refused("image dimensions out of range")


# --- the two blocks made anew ---

def _orientation(tiff: bytes) -> int:
    """Orientation (1 to 8) of an EXIF block, 1 when it says nothing readable."""
    try:
        tiff = tiff.removeprefix(b"Exif\0\0")
        order = {b"II": "<", b"MM": ">"}[tiff[:2]]
        at, = struct.unpack_from(order + "I", tiff, 4)
        count, = struct.unpack_from(order + "H", tiff, at)
        for entry in range(at + 2, at + 2 + 12 * count, 12):
            tag, kind, values, value = struct.unpack_from(order + "HHIH", tiff, entry)
            if tag == 0x0112:
                return value if kind == 3 and values == 1 and 1 <= value <= 8 else 1
    except (KeyError, struct.error):
        pass
    return 1


def _exif(orientation: int) -> bytes:
    """An EXIF block that holds the orientation and nothing else."""
    return b"MM\0*\0\0\0\x08" + struct.pack(">HHHIHHI", 1, 0x0112, 3, 1, orientation, 0, 0)


COLOUR_TAGS = {b"rXYZ", b"gXYZ", b"bXYZ", b"wtpt", b"chad", b"cicp", b"rTRC", b"gTRC", b"bTRC", b"kTRC",
               b"A2B0", b"A2B1", b"A2B2", b"B2A0", b"B2A1", b"B2A2"}


def _icc(profile: bytes) -> bytes:
    """The colour profile without its names, dates, makers and serial numbers (a screenshot carries its screen's);
    empty when it cannot be read: the picture is then shown as sRGB."""
    try:
        if profile[36:40] != b"acsp" or len(profile) > MAX_ICC:
            return b""
        count, = struct.unpack_from(">I", profile, 128)
        tags, places = {}, set()
        for at in range(132, 132 + 12 * min(count, 100), 12):
            name, start, size = struct.unpack_from(">4sII", profile, at)
            if name in COLOUR_TAGS:
                if start < 128 or start + size > len(profile):
                    return b""
                tags[name] = profile[start:start + size]
                places.add((start, size))
    except struct.error:
        return b""
    # tags may share a table, not overlap: a small file would be rewritten as a gigantic one
    if not tags or sum(size for _, size in places) > len(profile):
        return b""
    # a name and a copyright are mandatory, each version of the format with its own way to write them
    if profile[8] >= 4:
        said = b"mluc" + bytes(4) + struct.pack(">II4sII", 1, 12, b"enUS", 6, 28) + "RGB".encode("utf-16-be")
        tags |= {b"desc": said, b"cprt": said}
    else:
        tags |= {b"desc": b"desc" + bytes(4) + struct.pack(">I", 4) + b"RGB\0" + bytes(78), b"cprt": b"text" + bytes(4) + b"RGB\0"}
    table, body, places = b"", b"", {}
    start = 132 + 12 * len(tags)
    for name, value in tags.items():
        if value not in places:       # the three curves are often one
            places[value] = start + len(body)
            body += value + bytes(-len(value) % 4)
        table += struct.pack(">4sII", name, places[value], len(value))
    header = (bytes(4) + profile[8:24] + struct.pack(">6H", 2000, 1, 1, 0, 0, 0) + b"acsp" + bytes(4)
              + profile[44:48] + bytes(16) + profile[64:80] + bytes(48))
    return struct.pack(">I", start + len(body)) + header + struct.pack(">I", len(tags)) + table + body


# --- JPEG ---

# the first marker that is no part of the compressed picture. Not \xff+: a long run of them would be read again from each byte
SCAN_END = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
FRAMES = (0xC0, 0xC1, 0xC2)                                # baseline, extended, progressive: what browsers draw
MAX_DRAWN = 100                                            # a progressive picture has ten; each makes a reader walk all of it again
TABLES = (0xC4, 0xDB, 0xDD)                                # Huffman, quantisation, restart interval


def _segment(marker: int, body: bytes) -> bytes:
    return struct.pack(">BBH", 0xFF, marker, len(body) + 2) + body


def _jpeg(data: bytes, pixels) -> bytes:
    at, picture, density, colours, orientation, profile, frame, drawn = 2, bytearray(), None, None, None, {}, False, 0
    while True:
        if data[at] != 0xFF:
            raise Refused("unexpected bytes between two JPEG segments")
        while data[at] == 0xFF:
            at += 1
        marker = data[at]
        if marker == 0xD9:            # the end: a second image, a video or a trailer may follow, all left behind
            break
        length, = struct.unpack_from(">H", data, at + 1)
        body = data[at + 3:at + 1 + length]
        at += 1 + length
        if length < 2 or at > len(data):
            raise Refused("truncated image")
        if marker == 0xE0 and body[:5] == b"JFIF\0" and len(body) >= 12:
            density = body[5:12]                                       # its thumbnail stays behind
        elif marker == 0xE1 and body[:6] == b"Exif\0\0":
            orientation = orientation or _orientation(body)
        elif marker == 0xE2 and body[:12] == b"ICC_PROFILE\0" and len(body) > 14:
            profile[body[12]] = body[14:]
        elif marker == 0xEE and body[:5] == b"Adobe" and len(body) >= 12:
            colours = body[11:12]                                      # how the components are coded: needed for the right colours
        elif marker in FRAMES:
            height, width = struct.unpack_from(">HH", body, 1)
            _check_size(width, height, pixels)
            if frame:
                raise Refused("two pictures in one JPEG")
            frame = True
            picture += _segment(marker, body)
        elif marker in TABLES:
            picture += _segment(marker, body)
        elif marker == 0xDA:
            end = SCAN_END.search(data, at)
            if not frame or not end:
                raise Refused("truncated image")
            picture += _segment(marker, body) + data[at:end.start()]
            at, drawn = end.start(), drawn + 1
            if drawn > MAX_DRAWN:
                raise Refused("too many scans in this JPEG")
        elif not (0xE0 <= marker <= 0xEF or marker == 0xFE):           # an application's block or a comment: left behind
            raise Refused("unsupported JPEG")
    if not drawn:
        raise Refused("no picture in this JPEG")
    head = [b"\xff\xd8"]
    if density:
        head.append(_segment(0xE0, b"JFIF\0" + density + bytes(2)))
    if (orientation or 1) != 1:
        head.append(_segment(0xE1, b"Exif\0\0" + _exif(orientation)))
    colour = _icc(b"".join(profile[part] for part in sorted(profile)))
    parts = [colour[i:i + 65000] for i in range(0, len(colour), 65000)]
    head += [_segment(0xE2, b"ICC_PROFILE\0" + bytes((n, len(parts))) + part) for n, part in enumerate(parts, 1)]
    if colours:
        head.append(_segment(0xEE, b"Adobe\0\x64\0\0\0\0" + colours))
    return b"".join((*head, picture, b"\xff\xd9"))


# --- PNG ---

PNG = b"\x89PNG\r\n\x1a\n"
CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"cICP", b"acTL", b"fcTL", b"fdAT"}


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _png(data: bytes) -> bytes:
    at, kind, out, drawn, coloured = 8, b"", bytearray(PNG), False, False
    while kind != b"IEND":            # after the end: some editors leave the uncropped picture there
        length, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + length]
        crc, = struct.unpack_from(">I", data, at + 8 + length)
        if crc != zlib.crc32(kind + body):
            raise Refused("damaged PNG")
        if (kind == b"IHDR") != (at == 8):
            raise Refused("damaged PNG")
        at += 12 + length
        if kind == b"IHDR":
            _check_size(*struct.unpack_from(">II", body))
        drawn |= kind == b"IDAT"
        if kind in CHUNKS:
            out += _chunk(kind, body)
        elif kind == b"iCCP":
            if coloured:              # one at most, says the format: each costs the time to inflate it
                raise Refused("damaged PNG")
            coloured = True
            try:
                profile = _icc(zlib.decompressobj().decompress(body[body.index(b"\0") + 2:], MAX_ICC))
            except (ValueError, zlib.error):
                profile = b""
            if profile:
                out += _chunk(kind, b"RGB\0\0" + zlib.compress(profile))
        elif kind == b"eXIf":
            if (orientation := _orientation(body)) != 1:
                out += _chunk(kind, _exif(orientation))
        elif not kind[0] & 0x20:      # a capital first letter: the picture cannot be drawn without it
            raise Refused("unsupported PNG")
    if not drawn:
        raise Refused("no picture in this PNG")
    return bytes(out)


# --- WebP ---

FRAME = (b"ALPH", b"VP8 ", b"VP8L")


def _riff(data: bytes, at: int, end: int):
    while at < end:
        kind, length = struct.unpack_from("<4sI", data, at)
        if at + 8 + length > end:
            raise Refused("truncated image")
        yield kind, data[at + 8:at + 8 + length]
        at += 8 + length + length % 2


def _block(kind: bytes, body: bytes) -> bytes:
    return kind + struct.pack("<I", len(body)) + body + bytes(len(body) % 2)


def _webp(data: bytes) -> bytes:
    end = 8 + struct.unpack_from("<I", data, 4)[0]
    if end > len(data):
        raise Refused("truncated image")
    header, animation, frames, profile, orientation = None, b"", bytearray(), b"", 1
    for kind, body in _riff(data, 12, end):
        if kind == b"VP8X" and header is None:
            header = body[:10].ljust(10, b"\0")
            _check_size(*(int.from_bytes(body[at:at + 3], "little") + 1 for at in (4, 7)))
        elif kind == b"VP8 ":
            _check_size(*(side & 0x3FFF for side in struct.unpack_from("<HH", body, 6)))
        elif kind == b"VP8L":
            bits, = struct.unpack_from("<I", body, 1)
            _check_size((bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1)
        elif kind == b"ICCP":
            profile = _icc(body)
        elif kind == b"EXIF":
            orientation = _orientation(body)
        elif kind == b"ANIM":
            animation = _block(kind, body[:6])
        if kind in FRAME:
            frames += _block(kind, body)
        elif kind == b"ANMF":         # a frame holds blocks of its own, metadata too
            frame = bytearray(body[:16])
            for part in _riff(body, 16, len(body)):
                if part[0] in FRAME:
                    frame += _block(*part)
            frames += _block(kind, frame)
    if not frames:
        raise Refused("no picture in this WebP")
    out = b""
    if header is not None:            # the plain form has room for the picture only
        exif = _exif(orientation) if orientation != 1 else b""
        flags = header[0] & 0x12 | (0x20 if profile else 0) | (0x08 if exif else 0)      # transparency and animation as they were
        out = _block(b"VP8X", bytes((flags, 0, 0, 0)) + header[4:10]) + (_block(b"ICCP", profile) if profile else b"") + animation
        frames += _block(b"EXIF", exif) if exif else b""
    out += frames
    return b"RIFF" + struct.pack("<I", len(out) + 4) + b"WEBP" + out
