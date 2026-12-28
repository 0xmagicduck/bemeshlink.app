"""Images shared by link: nothing but the picture leaves the cleaner, the link and the object end on time, and a stranger
can neither guess, delete nor put back an image.

tests/fixtures/images/ holds one picture (64 x 48) written by ImageMagick, with the metadata a camera and an editor leave: EXIF (GPS
position, serial number, owner, maker note, thumbnail; turned a quarter in all but progressive.jpg), XMP, IPTC in a Photoshop block, a
comment, a screen's colour profile, a JFXX thumbnail, a second image and a video after the end of photo.jpg, an uncropped picture
after the end of shot.png. ExifTool reads all of it in the originals."""
import contextlib
import http.client
import io
import json
import re
import struct
import tempfile
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from tests import nokey  # noqa: F401
from meshinsight import api, images as IM
from meshinsight.imageclean import Refused, _exif, _orientation, clean
from meshinsight.render import _shell_links, render_image, render_images
from meshinsight.s3 import S3Error

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "meshinsight" / "web"
PICTURES = {file.name: file.read_bytes() for file in sorted((ROOT / "tests/fixtures/images").iterdir())}
TOKEN = "owner-token-for-the-tests-0123456789"
SECRETS = (b"Secret", b"SECRET", b"MAKERNOTE", b"SERIAL", b"Jeanne", b"I\0C\0C\0S\0E\0C", b"2026:12:24", b"Bruxelles", b"SECRMODL", b"xpacket", b"rdf:",
           b"8BIM", b"Photoshop", b"JFXX", b"MPF\0", b"GPS", b"ftyp", b"tEXt", b"zTXt", b"iTXt", b"tIME", b"XMP ")


def tiff_tags(data):
    """Every tag of the EXIF block a cleaned file holds, or {} without one."""
    at = data.find(b"MM\0*")
    if at < 0:
        return {}
    count, = struct.unpack_from(">H", data, at + 8)
    return {tag: value for tag, _, _, value in (struct.unpack_from(">HHIH", data, at + 10 + 12 * i) for i in range(count))}


def png_chunks(data):
    at, out = 8, []
    while at < len(data):
        length, kind = struct.unpack_from(">I4s", data, at)
        out.append((kind, data[at + 8:at + 8 + length]))
        at += 12 + length
    return out


def segments(data):
    """Markers of a JPEG up to the first scan, and everything from there."""
    at, out = 2, []
    while data[at + 1] != 0xDA:
        length, = struct.unpack_from(">H", data, at + 2)
        out.append((data[at + 1], data[at + 4:at + 2 + length]))
        at += 2 + length
    return out, data[at:]


class CleanTests(unittest.TestCase):
    def test_the_originals_do_hold_what_must_go(self):
        for name, data in PICTURES.items():
            for secret in (b"SecretCam", b"MAKERNOTE", b"BODYSERIAL", b"XMPSECRET", b"\xff\xd8\xff"):      # the last one: a thumbnail
                self.assertIn(secret, data, name)
        for secret in (b"IPTCSECRET", b"COMMENTSECRET", b"SCREENSERIAL", b"JFXX", b"MOTIONVIDEOSECRET"):
            self.assertIn(secret, PICTURES["photo.jpg"])
        self.assertIn(b"UNCROPPEDSECRET", PICTURES["shot.png"])

    def test_nothing_of_it_is_left(self):
        for name, data in PICTURES.items():
            kind, cleaned = clean(data)
            readable = cleaned
            if kind == "image/png":       # its texts and its profile are compressed
                readable += b"".join(zlib.decompress(body[body.index(b"\0") + 2:]) for chunk, body in png_chunks(cleaned) if chunk == b"iCCP")
            for secret in SECRETS:
                self.assertNotIn(secret, readable, name)
            self.assertEqual(cleaned.count(b"\xff\xd8\xff"), int(kind == "image/jpeg"), name)      # no thumbnail, no second image
            self.assertEqual(clean(cleaned), (kind, cleaned), name)           # nothing more to remove

    def test_the_way_up_is_kept_and_nothing_else_of_the_exif(self):
        for name, data in PICTURES.items():
            self.assertEqual(tiff_tags(clean(data)[1]), {} if name == "progressive.jpg" else {0x0112: 6}, name)
        for order in "<>":
            for value, kind, expected in ((3, 3, 3), (8, 3, 8), (0, 3, 1), (9, 3, 1), (6, 4, 1)):
                block = {"<": b"II*\0", ">": b"MM\0*"}[order] + struct.pack(order + "IHHHIHH", 8, 1, 0x0112, kind, 1, value, 0)
                self.assertEqual(_orientation(block), expected)
        self.assertEqual([_orientation(block) for block in (b"", b"II*\0", b"MM\0*\xff\xff\xff\xff", _exif(5))], [1, 1, 1, 5])

    def test_the_picture_itself_is_copied_byte_for_byte(self):
        for name in ("photo.jpg", "progressive.jpg"):
            before, after = segments(PICTURES[name]), segments(clean(PICTURES[name])[1])
            self.assertTrue(before[1].startswith(after[1]), name)
            self.assertEqual([s for s in before[0] if s[0] in (0xC0, 0xC2, 0xC4, 0xDB)], [s for s in after[0] if s[0] in (0xC0, 0xC2, 0xC4, 0xDB)], name)
            self.assertLessEqual({marker for marker, _ in after[0]}, {0xC0, 0xC2, 0xC4, 0xDB, 0xE0, 0xE1, 0xE2, 0xEE})
        before, after = (dict(png_chunks(data)) for data in (PICTURES["shot.png"].partition(b"UNCROPPED")[0], clean(PICTURES["shot.png"])[1]))
        self.assertEqual([before[kind] for kind in (b"IHDR", b"PLTE", b"IDAT")], [after[kind] for kind in (b"IHDR", b"PLTE", b"IDAT")])
        self.assertEqual(set(after), {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"iCCP", b"cHRM", b"eXIf"})
        for name, blocks in (("photo.webp", (b"VP8 ",)), ("lossless.webp", (b"VP8L",)), ("animated.webp", (b"ANIM", b"ANMF"))):
            for block in blocks:
                data = PICTURES[name]
                at = data.index(block)
                size, = struct.unpack_from("<I", data, at + 4)
                self.assertIn(data[at:at + 8 + size], clean(data)[1], name)

    def test_the_colours_keep_their_tables(self):
        cleaned = clean(PICTURES["photo.jpg"])[1]
        profile = next(body for marker, body in segments(cleaned)[0] if marker == 0xE2)[14:]
        self.assertEqual((struct.unpack(">I", profile[:4])[0], profile[36:40]), (len(profile), b"acsp"))
        tags = {profile[at:at + 4] for at in range(132, 132 + 12 * struct.unpack_from(">I", profile, 128)[0], 12)}
        self.assertEqual(tags, {b"rXYZ", b"gXYZ", b"bXYZ", b"wtpt", b"chad", b"rTRC", b"gTRC", b"bTRC", b"desc", b"cprt"})
        self.assertIn(struct.pack(">i", round(.5151 * 65536)), profile)       # Display P3 red

    def test_a_frame_of_an_animation_hides_nothing(self):
        data = PICTURES["animated.webp"]
        at = data.index(b"ANMF")
        size, = struct.unpack_from("<I", data, at + 4)
        frame = data[at + 8:at + 8 + size] + b"EXIF" + struct.pack("<I", 6) + b"SECRET"
        spoilt = data[:at] + b"ANMF" + struct.pack("<I", len(frame)) + frame + data[at + 8 + size:]
        spoilt = spoilt[:4] + struct.pack("<I", len(spoilt) - 8) + spoilt[8:]
        self.assertEqual(clean(spoilt), clean(data))

    def test_what_cannot_be_cleaned_is_refused(self):
        heic = b"\0\0\0\x18ftypheic\0\0\0\0mif1heic"
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>'
        for data in (b"", b"\xff\xd8\xff", heic, svg, b"GIF89a" + bytes(30), b"%PDF-1.7", b"<!doctype html>" + PICTURES["photo.jpg"], b"RIFF\4\0\0\0WEBP"):
            with self.assertRaises(Refused):
                clean(data)
        for name, data in PICTURES.items():
            whole = len(clean(data)[1])
            for cut in range(0, whole // 2, 7):
                with self.assertRaises(Refused, msg=(name, cut)):
                    clean(data[:cut])
        png = PICTURES["shot.png"]
        huge = struct.pack(">II", 60000, 60000) + png[24:29]
        with self.assertRaisesRegex(Refused, "dimensions"):
            clean(png[:16] + huge + struct.pack(">I", zlib.crc32(b"IHDR" + huge)) + png[33:])
        with self.assertRaisesRegex(Refused, "damaged"):
            clean(png[:20] + b"\1" + png[21:])

    def test_a_small_file_never_costs_much(self):
        """Each of these held the server for minutes, or grew sixteen times, before it was bounded."""
        photo, png, webp = PICTURES["photo.jpg"], PICTURES["shot.png"], PICTURES["photo.webp"]
        frame = b"\xff\xd8\xff\xc0\0\x0b\x08\0\x30\0\x40\x01\x01\x11\0"
        with self.assertRaises(Refused):
            clean(frame + b"\xff\xda\0\x02" + b"\xff" * (4 << 20))
        self.assertEqual(clean(frame + b"\xff\xda\0\x02" + b"\xff" * (4 << 20) + b"\0\xff\xd9")[0], "image/jpeg")
        self.assertEqual(clean(frame + b"\xff\xda\0\x02\x11" * 100 + b"\xff\xd9")[0], "image/jpeg")
        with self.assertRaisesRegex(Refused, "too many scans"):         # each has whoever draws it walk the whole picture again
            clean(frame + b"\xff\xda\0\x02\x11" * 101 + b"\xff\xd9")
        size = 3 << 20
        names = (b"rXYZ", b"gXYZ", b"bXYZ", b"wtpt", b"chad", b"rTRC", b"gTRC", b"bTRC", b"A2B0", b"A2B1", b"B2A0", b"B2A1")
        table = b"".join(struct.pack(">4sII", name, 400, size - 400 - n) for n, name in enumerate(names))
        profile = (bytes(36) + b"acsp" + bytes(88) + struct.pack(">I", len(names)) + table).ljust(size, b"\1")
        parts = [profile[at:at + 65000] for at in range(0, size, 65000)]
        spoilt = photo[:2] + b"".join(b"\xff\xe2" + struct.pack(">H", len(part) + 16) + b"ICC_PROFILE\0" + bytes((n, len(parts))) + part
                                      for n, part in enumerate(parts, 1)) + clean(photo)[1][2:].replace(b"ICC_PROFILE", b"xxx_PROFILE")
        self.assertLess(len(clean(spoilt)[1]), len(photo))
        colours = b"ICCP" + struct.pack("<I", size) + profile
        body = webp[12:30] + colours + webp[webp.index(b"VP8 "):]
        self.assertLess(len(clean(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body)[1]), len(webp))
        chunk = b"iCCP" + b"x\0\0" + zlib.compress(b"not a profile")
        chunk = struct.pack(">I", len(chunk) - 4) + chunk + struct.pack(">I", zlib.crc32(chunk))
        plain = png[:33] + b"".join(struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
                                    for kind, body in png_chunks(clean(png)[1])[1:] if kind != b"iCCP")
        clean(plain[:33] + chunk + plain[33:])
        with self.assertRaisesRegex(Refused, "damaged"):
            clean(plain[:33] + chunk * 2 + plain[33:])

    def test_a_damaged_file_never_raises_anything_else(self):
        for name, data in PICTURES.items():
            for at in range(0, len(data), 3):
                with contextlib.suppress(Refused):
                    clean(data[:at] + bytes((data[at] ^ 0xFF,)) + data[at + 1:])


class Bucket:
    """The four calls images.py makes to the bucket, in memory."""

    def __init__(self):
        self.objects, self.down = {}, False

    def _up(self):
        if self.down:
            raise S3Error(500, "bucket down")

    def put(self, key, body, content_type):
        self._up()
        self.objects[key] = body

    def delete(self, key):
        self._up()
        return self.objects.pop(key, None) is not None

    def request(self, method, key, sink, max_bytes):
        self._up()
        if key not in self.objects:
            return 404, {}, b"NoSuchKey"
        sink.write(self.objects[key])
        return 200, {}, b""


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.bucket, self.told, self.clock = Bucket(), [], 1_800_000_000.0
        self.images = IM.Images(IM.Store(Path(folder.name) / "images.db"), self.bucket, TOKEN, origin="https://example.org",
                                alert=lambda message, lang: self.told.append((message, lang)))
        servers = []

        class Capture(ThreadingHTTPServer):
            def serve_forever(self, *args):
                servers.append(self)

            def server_close(self):
                pass
        clock = patch.object(IM.time, "time", lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        with patch.object(api, "ThreadingHTTPServer", Capture):
            api.serve(api.Snapshot(Path(folder.name) / "report.json"), "127.0.0.1", 0, images=self.images)
        self.server = servers[0]
        for quiet in (patch.object(BaseHTTPRequestHandler, "log_message", lambda *args: None), contextlib.redirect_stderr(io.StringIO())):
            quiet.__enter__()
            self.addCleanup(quiet.__exit__, None, None, None)
        threading.Thread(target=ThreadingHTTPServer.serve_forever, args=(self.server,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, method="GET", body=None, token=None, address=None, **headers):
        if token:
            headers["Authorization"] = "Bearer " + token
        if address:
            headers["X-Forwarded-For"] = address
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        with contextlib.closing(connection):
            connection.request(method, path, body, {name.replace("_", "-"): value for name, value in headers.items()})
            response = connection.getresponse()
            return response.status, dict(response.getheaders()), response.read()

    def send(self, name="photo.jpg", keep=3600, **more):
        status, _, raw = self.call(f"{IM.API}?keep={keep}", "POST", PICTURES[name], **more)
        self.assertEqual(status, 200, raw)
        return json.loads(raw)

    def report(self, image, **more):
        return self.call(f"{IM.API}/{image}/report", "POST", json.dumps({"text": "My house", "lang": "nl"}), Content_Type="application/json", **more)[0]

    def state(self, image):
        status, _, raw = self.call(IM.VIEW + image)
        return status, re.search(rb'<main[^>]*data-state="(\w+)"', raw)[1].decode()

    def test_an_image_is_stored_clean_and_served_as_what_it_is(self):
        for name, kind in (("photo.jpg", "image/jpeg"), ("shot.png", "image/png"), ("photo.webp", "image/webp")):
            sent = self.send(name, Content_Type="text/html")       # what the sender says of the type counts for nothing
            cleaned = clean(PICTURES[name])[1]
            self.assertEqual(self.bucket.objects[sent["id"]], cleaned)
            status, headers, raw = self.call(f"{sent['path']}/image")
            self.assertEqual((status, headers["Content-Type"], raw), (200, kind, cleaned))
            self.assertEqual((headers["Cache-Control"], headers["X-Content-Type-Options"], headers["Content-Length"]),
                             ("private, no-store", "nosniff", str(len(cleaned))))
            self.assertIn("sandbox", headers["Content-Security-Policy"])
            self.assertNotIn("ETag", headers)
            self.assertEqual(self.state(sent["id"]), (200, "live"))
        self.assertEqual(self.call(f"{sent['path']}/image", "HEAD")[2], b"")

    def test_the_link_stops_on_the_second_and_the_object_goes(self):
        for keep in IM.KEEP_S:
            sent = self.send(keep=keep, address=f"203.0.113.{IM.KEEP_S.index(keep)}")
            self.assertEqual(sent["expires"], self.clock + keep)
            self.clock += keep - 1
            self.images.sweep()
            self.assertEqual((self.call(sent["path"] + "/image")[0], self.state(sent["id"])), (200, (200, "live")))
            self.clock += 1
            self.assertEqual((self.call(sent["path"] + "/image")[0], self.state(sent["id"])), (404, (404, "gone")))
            self.assertIn(sent["id"], self.bucket.objects)
            self.images.sweep()
            self.assertEqual((self.bucket.objects, self.images.store.over(self.clock)), ({}, []))

    def test_a_bucket_that_does_not_answer_is_asked_again(self):
        sent = self.send()
        self.bucket.down = True
        self.assertEqual(self.call(sent["path"] + "/image")[0], 503)
        self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", PICTURES["photo.jpg"])[0], 503)
        self.assertEqual(self.call(f"{IM.API}/{sent['id']}", "DELETE", token=sent["token"])[0], 200)
        self.assertEqual(self.call(sent["path"] + "/image")[0], 404)       # dead at once, stored still
        self.images.sweep()
        self.assertEqual((list(self.bucket.objects), len(self.images.store.over(self.clock))), ([sent["id"]], 1))
        self.bucket.down = False
        self.images.sweep()
        self.assertEqual((self.bucket.objects, self.images.store.over(self.clock)), ({}, []))
        late, = self.images.store.over(self.clock + IM.PENDING_S)       # the upload the bucket did not confirm may still land
        self.bucket.objects[late] = b"late"
        self.clock += IM.PENDING_S
        self.images.sweep()
        self.assertEqual((self.bucket.objects, self.images.store.over(self.clock)), ({}, []))

    def test_an_upload_that_never_ended_is_cleaned_up(self):
        self.images.store.reserve("a" * 22, "token", "client", "image/png", 10, self.clock, 86400)
        self.bucket.objects["a" * 22] = b"half"
        self.assertEqual(self.state("a" * 22), (404, "gone"))
        self.images.sweep(self.clock + IM.PENDING_S - 1)
        self.assertTrue(self.bucket.objects)
        self.images.sweep(self.clock + IM.PENDING_S)
        self.assertFalse(self.bucket.objects)

    def test_only_its_sender_or_the_owner_deletes_an_image(self):
        sent, other = self.send(), self.send("shot.png")
        path = f"{IM.API}/{sent['id']}"
        for token in (None, "wrong", other["token"], "é"):
            self.assertEqual(self.call(path, "DELETE", token=token)[0], 401)
        self.assertEqual(self.call(path, "DELETE", token=sent["token"], Origin="https://elsewhere.example")[0], 403)
        self.assertEqual(self.call(path, "DELETE", token=sent["token"])[0], 200)
        self.assertEqual(self.call(path, "DELETE", token=sent["token"])[0], 404)
        self.assertEqual(self.call(f"{IM.API}/{other['id']}", "DELETE", token=TOKEN)[0], 200)
        self.assertEqual(self.bucket.objects, {})

    def test_a_report_hides_until_the_owner_has_looked(self):
        sent = self.send()
        path = f"{IM.API}/{sent['id']}"
        self.assertEqual(self.report(sent["id"]), 200)
        self.assertEqual(self.state(sent["id"]), (200, "reported"))
        self.assertEqual(self.call(sent["path"] + "/image")[0], 404)
        self.assertEqual((len(self.told), self.told[0][1]), (1, "nl"))
        for part in (f"https://example.org/i/{sent['id']}", "My house"):
            self.assertIn(part, self.told[0][0])
        self.assertEqual((self.report(sent["id"]), len(self.told)), (200, 1))        # said twice, told once
        for token in (None, sent["token"]):
            self.assertEqual(self.call(path, token=token)[0], 401)
            self.assertEqual(self.call(path + "/restore", "POST", token=token)[0], 401)
        self.assertEqual(json.loads(self.call(path, token=TOKEN)[2])["report"], "My house")
        self.assertEqual(self.call(sent["path"] + "/image", token=TOKEN)[0], 200)
        self.assertEqual(self.call(path + "/restore", "POST", token=TOKEN)[0], 200)
        self.assertEqual(self.state(sent["id"]), (200, "live"))
        self.assertEqual((self.report(sent["id"]), self.state(sent["id"])), (409, (200, "live")))
        self.clock += 3600
        self.assertEqual(self.report(sent["id"]), 404)

    def test_half_an_emoji_in_a_report_does_not_save_the_image(self):
        sent = self.send()
        self.assertEqual(self.call(f"{IM.API}/{sent['id']}/report", "POST", '{"text": "no \\ud83d"}', Content_Type="application/json")[0], 200)
        self.assertEqual((self.state(sent["id"]), len(self.told)), ((200, "reported"), 1))

    def test_wrong_requests_are_refused(self):
        photo = PICTURES["photo.jpg"]
        for path, body, status in ((IM.API, photo, 400), (f"{IM.API}?keep=5", photo, 400), (f"{IM.API}?keep=x", photo, 400), (f"{IM.API}?keep=3600", b"", 400),
                                   (f"{IM.API}?keep=3600", b"<svg/>", 415)):
            self.assertEqual(self.call(path, "POST", body, address=f"203.0.113.{len(body) % 200}")[0], status, path)
        with patch.object(IM, "MAX_BYTES", 100):
            self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", photo)[0], 413)
        self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", photo, Origin="https://elsewhere.example")[0], 403)
        self.assertEqual(self.call("/share", "POST", b"x")[0], 405)
        for path in ("/i/short", "/i/" + "a" * 22, "/i/" + "0" * 22, "/i/%22%3E%3Cscript%3E"):
            status, _, raw = self.call(path)
            self.assertEqual((status, b'data-id=""' in raw), (404, True), path)
            self.assertEqual(self.call(path + "/image")[0], 404)
        self.assertEqual(self.bucket.objects, {})

    def test_the_limits(self):
        codes = [self.call(f"{IM.API}?keep=3600", "POST", PICTURES["shot.png"], address="2001:db8::1")[0] for _ in range(8)]
        self.assertEqual(codes, [200] * 6 + [429] * 2)
        self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", PICTURES["shot.png"], address="2001:db8:0:1::2")[0], 429)      # the same customer
        self.images.writes = api.RateLimiter(1000)
        with patch.object(IM, "MINE", 7):
            self.send(address="2001:db8::1")
            self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", PICTURES["shot.png"], address="2001:db8::1")[0], 429)
            self.send(address="203.0.113.9")
        with patch.object(IM, "ALL_BYTES", 10):
            self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", PICTURES["shot.png"], address="203.0.113.10")[0], 503)
        with self.images.uploads.place("203.0.113.11"), self.images.uploads.place("203.0.113.11"):
            self.assertEqual(self.call(f"{IM.API}?keep=3600", "POST", PICTURES["shot.png"], address="203.0.113.11")[0], 503)
            self.send(address="203.0.113.12")
        sent = self.send(address="203.0.113.11")
        self.assertFalse(self.images.uploads.now)
        self.images.views_now = IM.Busy(1, 1)
        with self.images.views_now.place("198.51.100.1"):
            self.assertEqual(self.call(sent["path"] + "/image")[0], 503)
        self.assertEqual(self.call(sent["path"] + "/image")[0], 200)
        self.images.views_now = IM.Busy(1, 1)       # the reader has it all before the server gives the place back
        with patch.object(IM, "VIEW_S", -1), self.assertRaises(http.client.HTTPException):      # too slow a reader is cut off
            self.call(sent["path"] + "/image")
        self.assertNotIn("203.0.113", (self.images.store.path).read_bytes().decode("latin-1"))      # a keyed hash, never the address

    def test_links_are_long_and_never_alike(self):
        self.images.writes = api.RateLimiter(1000)
        links = {self.send()["id"] for _ in range(20)}
        self.assertEqual(len(links), 20)
        self.assertGreater(len(IM.ALPHABET) ** 22, 2 ** 128)
        for link in links:
            self.assertRegex(link, IM.ID)

    def test_pages_and_languages(self):
        for path, lang in IM.PAGES.items():
            status, headers, raw = self.call(path)
            self.assertEqual((status, f'<html lang="{lang}"' in raw.decode()), (200, True))
            self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        sent = self.send()
        for asked, spoken, lang in (("", "nl-BE,nl;q=0.9,en;q=0.8", "nl"), ("", "de,en;q=0.5", "en"), ("", "de", "fr"), ("?lang=en", "nl", "en"), ("?lang=xx", "nl", "nl")):
            _, headers, raw = self.call(sent["path"] + asked, Accept_Language=spoken)
            self.assertIn(f'<html lang="{lang}"', raw.decode())
            self.assertEqual((headers["Cache-Control"], headers["X-Robots-Tag"]), ("no-store", "noindex"))
            self.assertNotIn(b"og:image", raw)          # a chat application would keep its copy
            self.assertNotRegex(raw.decode(), r"__[A-Z_]{2,}__")


class SetupTests(unittest.TestCase):
    ENV = {"BEMESH_COMPUTE_ADMIN_SECRET": "s" * 43, "BEMESH_IMAGES_S3_ENDPOINT": "https://account.eu.r2.cloudflarestorage.com",
           "BEMESH_IMAGES_S3_BUCKET": "pictures", "BEMESH_IMAGES_S3_KEY": "key", "BEMESH_IMAGES_S3_SECRET": "secret"}

    def test_it_needs_its_bucket_and_an_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "images.db"
            with patch.dict("os.environ", self.ENV, clear=True):
                self.assertEqual(IM.from_environment(path).bucket.path("abc"), "/pictures/abc")
            for missing in self.ENV:
                with patch.dict("os.environ", {k: v for k, v in self.ENV.items() if k != missing}, clear=True), self.assertRaises(ValueError):
                    IM.from_environment(path)

    def test_the_owner_reads_the_reports_in_one_request_that_takes_no_place(self):
        from meshinsight import support
        with tempfile.TemporaryDirectory() as folder:
            room = support.Support(support.Store(Path(folder) / "support.db"), support.DEFAULTS, "s" * 43, None)
            for n in range(support.DAILY_ALL + 1):
                room.file(f"Image signalée {n}", "nl")
            one, = room.store.inbox(1e10)["threads"]
            self.assertEqual((one["category"], one["state"]), ("security", "waiting"))
            said = [message["text"] for message in room.store.admin_thread(one["id"], 1e10)["messages"]]
            self.assertEqual((len(said), said[-1]), (support.DAILY_ALL + 1, f"Image signalée {support.DAILY_ALL}"))
            room.store.manage(one["id"], "close", 1e10)
            room.file("Une autre", "fr")
            self.assertEqual(len({thread["id"] for thread in room.store.inbox(1e10)["threads"]}), 2)
            visitor = {"lang": "fr", "category": "security", "contact": "", "context": {}, "transcript": [], "message": "Bonjour"}
            self.assertTrue(room.store.create("v" * 43, "visitor", visitor, 1e10)[1])          # still room for a person

    def test_the_deployment_knows_the_addresses(self):
        caddy = (ROOT / "deploy/digitalocean/mesh.caddy").read_text(encoding="utf-8")
        routes = re.search(r"@api path ([^\n]*)", caddy)[1].split()
        for path in (*IM.PAGES, IM.VIEW + "*"):
            self.assertIn(path, routes)
        backed_up = re.search(r"for bucket in ([^;]*);", (ROOT / "deploy/vps/backup.sh").read_text(encoding="utf-8"))[1]
        self.assertNotIn("images", backed_up)           # a copy would outlive the image
        with patch.dict("os.environ", {IM.FLAG: "1"}):
            self.assertIn("/delen", [link["href"] for link in _shell_links({"code": "be"}, "nl")])
        with patch.dict("os.environ", clear=True):
            self.assertNotIn("/delen", [link["href"] for link in _shell_links({"code": "be"}, "nl")])


class PageTests(unittest.TestCase):
    def test_every_string_is_translated_and_no_key_is_dead(self):
        keys = set()
        for name in ("images.html", "image.html"):
            template = (WEB / name).read_text(encoding="utf-8")
            for match in re.finditer(r'\b(?:alt|aria-label|placeholder|content)="([^"]+)"|>([^<>]+)<', template):
                if key := next(filter(None, match.groups())).strip():
                    keys.add(key)
        script = (WEB / "images.js").read_text(encoding="utf-8")
        keys |= set(re.findall(r'\bT\("((?:[^"\\]|\\.)*)"\)', script))
        for lang in ("fr", "nl"):
            messages = json.loads((WEB / f"images.{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual((sorted(keys - set(messages)), sorted(set(messages) - keys)), ([], []), lang)

    def test_nothing_is_left_in_english(self):
        for lang in ("fr", "nl"):
            for page in (render_images(lang), render_image(lang)):
                text = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S)
                for word in ("Preview of", "The shared image", "The reported image", "Anyone", "Owner access"):
                    self.assertNotIn(word, text)

    def test_the_page_and_the_server_agree(self):
        self.assertEqual([int(v) for v in re.findall(r'name="keep" value="(\d+)"', (WEB / "images.html").read_text(encoding="utf-8"))], list(IM.KEEP_S))
        self.assertIn("MAX_BYTES = 15 * 1024 * 1024;", (WEB / "images.js").read_text(encoding="utf-8"))
        self.assertEqual(IM.MAX_BYTES, 15 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
