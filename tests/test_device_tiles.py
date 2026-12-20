"""Raster packs for the T-Deck (scripts/device_tiles/build.py): tile maths, PNG in, QOI and bundles out."""
import importlib.util
import pathlib
import struct
import unittest
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("device_tiles", ROOT / "scripts" / "device_tiles" / "build.py")
dt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dt)


def qoi_decode(data):
    """Reference QOI decoder (spec order), RGB out."""
    assert data[:4] == b"qoif"
    w, h, ch, _ = struct.unpack(">IIBB", data[4:14])
    index, r, g, b, pos, out = [(0, 0, 0, 0)] * 64, 0, 0, 0, 14, []
    a = 255
    while len(out) < w * h:
        op = data[pos]
        pos += 1
        if op == 0xFE:
            r, g, b = data[pos:pos + 3]
            pos += 3
        elif op >> 6 == 0:
            r, g, b, a = index[op]
        elif op >> 6 == 1:
            r, g, b = (r + ((op >> 4) & 3) - 2) & 255, (g + ((op >> 2) & 3) - 2) & 255, (b + (op & 3) - 2) & 255
        elif op >> 6 == 2:
            dg = (op & 63) - 32
            nb = data[pos]
            pos += 1
            r, g, b = (r + dg + (nb >> 4) - 8) & 255, (g + dg) & 255, (b + dg + (nb & 15) - 8) & 255
        else:
            out.extend([(r, g, b)] * ((op & 63) + 1))
            continue
        index[(r * 3 + g * 5 + b * 7 + a * 11) % 64] = (r, g, b, a)
        out.append((r, g, b))
    assert data[pos:] == b"\x00" * 7 + b"\x01"
    return w, h, out


def png(w, h, rows, filt=0):
    raw = b"".join(bytes([filt]) + row for row in rows)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class DeviceTiles(unittest.TestCase):
    def test_tile_maths(self):
        self.assertEqual(dt.tile_xy(4.3528, 50.8466, 16), (33560, 21984))   # Brussels, checked against OSM
        self.assertEqual(dt.tile_xy(-180, 85.06, 3), (0, 0))
        self.assertEqual(dt.bundles_in((4.35, 50.84, 4.36, 50.85), 16), [(8389, 5495), (8389, 5496), (8390, 5495), (8390, 5496)])

    def test_png_filters(self):
        rows = [bytes([10, 20, 30, 11, 21, 31]), bytes([12, 22, 32, 13, 23, 33])]
        self.assertEqual(dt.decode_png(png(2, 2, rows)), (2, 2, 3, b"".join(rows)))
        # Sub filter: each byte is the delta to the pixel on its left
        sub = [bytes([10, 20, 30, 1, 1, 1])]
        self.assertEqual(dt.decode_png(png(2, 1, sub, 1))[3], bytes([10, 20, 30, 11, 21, 31]))

    def test_qoi_round_trip_snaps_to_rgb565(self):
        w, h = 70, 3   # a run longer than 62, index hits, small and large differences
        px = bytearray()
        for i in range(w * h):
            c = (20, 20, 22) if i < 65 else ((200, 10, 90) if i % 3 == 0 else (21, 22, 25) if i % 3 == 1 else (250, 250, 250))
            px += bytes(c + (255,))
        q = dt.qoi_encode(w, h, 4, bytes(px))
        dw, dh, out = qoi_decode(q)
        self.assertEqual((dw, dh), (w, h))
        for i, (r, g, b) in enumerate(out):
            self.assertEqual((r, g, b), dt.snap565(*px[4 * i:4 * i + 3]))
            # exact in RGB565: the device keeps the top bits
            self.assertEqual(dt.snap565(r, g, b), (r, g, b))

    def test_bundle_round_trip(self):
        tiles = {(0, 0): b"qoif-a", (3, 2): b"qoif-bb"}
        blob = dt.pack_bundle(16, 8390, 5496, tiles)
        self.assertEqual(blob[:4], b"BMT1")
        self.assertEqual(len(blob), dt.HEADER + 13)
        self.assertEqual(dt.read_bundle(blob), (16, 8390, 5496, tiles))
        with self.assertRaises(ValueError):
            dt.read_bundle(blob[:-1])


if __name__ == "__main__":
    unittest.main()
