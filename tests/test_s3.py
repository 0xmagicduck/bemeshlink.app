"""The S3 client: Signature V4 against the published AWS vectors, then its requests and presigned uploads against
``FakeSpaces``, a local HTTP server that checks signatures the way S3 does (presigned query and Authorization header,
expiry, every signed header, the body's hash and Content-MD5) and answers CORS preflights. No real bucket is contacted.
"""
import base64
import hashlib
import hmac
import http.client
import io
import random
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit

from meshinsight import s3 as S3M

KEY_ID, SECRET, REGION, BUCKET = "TESTKEYID0000", "test-secret-not-a-real-key", "ams3", "pictures-test"
CORS_HEADERS = "content-md5, content-type, x-amz-acl"


# --------------------------------------------------------------------------- fake Spaces
class FakeSpaces:
    def __init__(self):
        self.objects, self.log = {}, []
        self.lock = threading.Lock()
        self.fail_get = 0               # answer 500 to that many GETs
        self.cut = False                # the connection breaks before the end of a GET
        self.head_delay = 0.0
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self, status, body=b"", headers=None):
                self.send_response(status)
                origin = self.headers.get("Origin")
                if origin:
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Vary", "Origin")
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                if "Content-Length" not in (headers or {}):
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _key(self):
                path = unquote(urlsplit(self.path).path)
                prefix = f"/{BUCKET}/"
                return path[len(prefix):] if path.startswith(prefix) else None

            def _verify(self, body):
                u = urlsplit(self.path)
                q = dict(parse_qsl(u.query, keep_blank_values=True))
                hdrs = {k.lower(): v for k, v in self.headers.items()}
                if "X-Amz-Signature" in q:
                    sig = q.pop("X-Amz-Signature")
                    date, exp = q["X-Amz-Date"], int(q["X-Amz-Expires"])
                    t = datetime.strptime(date, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()
                    if time.time() > t + exp:
                        return "expired"
                    if q["X-Amz-Credential"] != f"{KEY_ID}/{date[:8]}/{REGION}/s3/aws4_request":
                        return "credential"
                    names = q["X-Amz-SignedHeaders"].split(";")
                    payload = S3M.UNSIGNED
                else:
                    auth = hdrs.get("authorization", "")
                    if not auth.startswith(S3M.ALGORITHM):
                        return "anonymous"
                    parts = dict(p.strip().split("=", 1) for p in auth[len(S3M.ALGORITHM):].split(","))
                    sig, names, date = parts["Signature"], parts["SignedHeaders"].split(";"), hdrs["x-amz-date"]
                    payload = hdrs["x-amz-content-sha256"]
                    if payload != hashlib.sha256(body).hexdigest():
                        return "payload"
                missing = [n for n in names if n not in hdrs]
                if missing:
                    return "unsigned " + ",".join(missing)
                canon, _ = S3M.canonical_request(self.command, u.path and unquote(u.path), q, {n: hdrs[n] for n in names}, payload)
                if not hmac.compare_digest(sig, S3M.signature(SECRET, date, REGION, canon)):
                    return "signature"
                return None

            def do_OPTIONS(self):
                fake.log.append(("OPTIONS", self.path))
                self._reply(200, headers={"Access-Control-Allow-Methods": "PUT", "Access-Control-Allow-Headers": CORS_HEADERS,
                                          "Access-Control-Max-Age": "300"})

            def do_PUT(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(n)
                why = self._verify(body)
                fake.log.append(("PUT", self._key(), why))
                if why:
                    return self._reply(403, why.encode())
                # as measured on Spaces (Dec. 2026): Content-MD5 is enforced, x-amz-checksum-sha256 is not
                want = self.headers.get("Content-MD5")
                if want and want != base64.b64encode(hashlib.md5(body).digest()).decode():
                    return self._reply(400, b"BadDigest")
                with fake.lock:
                    fake.objects[self._key()] = (body, self.headers.get("Content-Type"))
                self._reply(200, headers={"ETag": '"' + hashlib.md5(body).hexdigest() + '"'})

            def do_HEAD(self):
                time.sleep(fake.head_delay)
                why = self._verify(b"")
                fake.log.append(("HEAD", self._key(), why))
                if why:
                    return self._reply(403)
                obj = fake.objects.get(self._key())
                if obj is None:
                    return self._reply(404)
                self._reply(200, headers={"Content-Length": str(len(obj[0])), "Content-Type": obj[1] or "binary/octet-stream",
                                          "ETag": '"' + hashlib.md5(obj[0]).hexdigest() + '"'})

            def do_GET(self):
                why = self._verify(b"")
                fake.log.append(("GET", self._key(), why))
                if why:
                    return self._reply(403)
                with fake.lock:
                    if fake.fail_get > 0:
                        fake.fail_get -= 1
                        return self._reply(500, b"InternalError")
                obj = fake.objects.get(self._key())
                if obj is None:
                    return self._reply(404, b"NoSuchKey")
                self._reply(200, obj[0][:-1] if fake.cut else obj[0], {"Content-Type": obj[1] or "binary/octet-stream", "Content-Length": str(len(obj[0]))})
                self.close_connection = True

            def do_DELETE(self):
                why = self._verify(b"")
                fake.log.append(("DELETE", self._key(), why))
                if why:
                    return self._reply(403)
                with fake.lock:
                    existed = fake.objects.pop(self._key(), None) is not None
                self._reply(204 if existed else 204)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.endpoint = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def client(self):
        return S3M.S3(self.endpoint, BUCKET, KEY_ID, SECRET, REGION, addressing="path", timeout=5)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def phone_put(url, body, headers):
    """What the browser does with a presigned URL: a PUT with the given headers and the body."""
    u = urlsplit(url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=5)
    c.request("PUT", u.path + "?" + u.query, body, headers)
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def jpeg(w=640, h=480, n=20000, seed=0):
    """A JPEG as far as its markers go (APP0, SOF0, SOS, entropy bytes without 0xFF, EOI)."""
    app0 = b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0\x00\x11\x08" + h.to_bytes(2, "big") + w.to_bytes(2, "big") + b"\x03\x01\x22\x00\x02\x11\x01\x03\x11\x01"
    sos = b"\xff\xda\x00\x0c\x03\x01\x00\x02\x11\x03\x11\x00\x3f\x00"
    return b"\xff\xd8" + app0 + sof + sos + random.Random(seed).randbytes(n).replace(b"\xff", b"\xfe") + b"\xff\xd9"


# --------------------------------------------------------------------------- signing
class TestSigV4(unittest.TestCase):
    def test_aws_presigned_url_vector(self):
        t = datetime(2013, 5, 24, tzinfo=timezone.utc).timestamp()
        c = S3M.S3("https://s3.amazonaws.com", "examplebucket", "AKIAIOSFODNN7EXAMPLE",
                   "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1")
        url = c.presign("GET", "test.txt", 86400, now=t)
        self.assertTrue(url.startswith("https://examplebucket.s3.amazonaws.com/test.txt?X-Amz-Algorithm=AWS4-HMAC-SHA256"))
        self.assertTrue(url.endswith("X-Amz-Signature=aeeed9bbccd4d02ee5c0109b86d86835f995330da4c265957d157751f604d404"))

    def test_aws_header_vector(self):
        hd = {"host": "examplebucket.s3.amazonaws.com", "range": "bytes=0-9", "x-amz-content-sha256": S3M.EMPTY_SHA256,
              "x-amz-date": "20130524T000000Z"}
        canon, signed = S3M.canonical_request("GET", "/test.txt", {}, hd, S3M.EMPTY_SHA256)
        self.assertEqual(signed, "host;range;x-amz-content-sha256;x-amz-date")
        self.assertEqual(S3M.signature("wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "20130524T000000Z", "us-east-1", canon),
                         "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")

    def test_spaces_addressing_and_signed_upload_headers(self):
        c = S3M.S3("https://ams3.digitaloceanspaces.com", "pictures", "K", "S", "ams3")
        self.assertEqual(c.origin(), "https://pictures.ams3.digitaloceanspaces.com")
        url = c.presign("PUT", "incoming/x/0000.jpg", 300,
                        {"Content-Type": "image/jpeg", "Content-Length": 123, "Content-MD5": "abc="})
        self.assertIn("X-Amz-SignedHeaders=content-length%3Bcontent-md5%3Bcontent-type%3Bhost", url)
        self.assertIn("%2Fams3%2Fs3%2Faws4_request", url)
        with self.assertRaises(ValueError):
            c.presign("PUT", "k", 8 * 86400)


class TestFakeSpaces(unittest.TestCase):
    def setUp(self):
        self.fake = FakeSpaces()
        self.addCleanup(self.fake.close)
        self.s3 = self.fake.client()

    def test_server_requests(self):
        self.assertIsNone(self.s3.head("a/b.json"))
        self.s3.put("a/b.json", b"{}")
        self.assertEqual(self.s3.head("a/b.json")["size"], 2)
        sink = io.BytesIO()
        self.assertEqual((self.s3.get_to("a/b.json", sink, 2), sink.getvalue()), (2, b"{}"))
        with self.assertRaises(S3M.S3Error):
            self.s3.get_to("a/b.json", io.BytesIO(), 1)
        self.fake.cut = True            # half a photo is not a photo
        with self.assertRaisesRegex(S3M.S3Error, "cut short"):
            self.s3.get_to("a/b.json", io.BytesIO(), 2)
        self.s3.delete("a/b.json")
        self.assertIsNone(self.s3.head("a/b.json"))

    def test_a_large_upload_may_last_longer_than_the_timeout(self):
        """The photos of a scan weigh a hundred megabytes: the limit is for a bucket that stops reading, not for a slow one."""
        got = []

        class Slow(BaseHTTPRequestHandler):
            def do_PUT(self):
                left = int(self.headers["Content-Length"])
                while left:
                    left -= len(self.rfile.read(min(left, 1 << 20)))
                    time.sleep(0.02)
                got.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass
        with ThreadingHTTPServer(("127.0.0.1", 0), Slow) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                s3 = S3M.S3(f"http://127.0.0.1:{server.server_port}", BUCKET, KEY_ID, SECRET, REGION, "path", timeout=0.4)
                s3.put("large", bytes(50 << 20))
            finally:
                server.shutdown()
        self.assertEqual(got, [f"/{BUCKET}/large"])

    def test_the_bucket_enforces_the_signed_size_checksum_and_expiry(self):
        pic = jpeg()
        headers = {"Content-Type": "image/jpeg", "Content-Length": str(len(pic)), "x-amz-acl": "private",
                   "Content-MD5": base64.b64encode(hashlib.md5(pic).digest()).decode()}
        url = self.s3.presign("PUT", "incoming/0.jpg", 300, headers)
        sent = {k: v for k, v in headers.items() if k != "Content-Length"}                # the browser sets this one itself
        self.assertEqual(phone_put(url, pic + b"extra", sent)[0], 403)                    # larger than signed
        self.assertEqual(phone_put(url, pic[:-1] + b"\x00", sent)[0], 400)               # same size, other bytes
        self.assertEqual(phone_put(url, pic, {**sent, "x-amz-acl": "public-read"})[0], 403)
        old = self.s3.presign("PUT", "incoming/0.jpg", 300, {"Content-Type": "image/jpeg"}, now=time.time() - 600)
        self.assertEqual(phone_put(old, pic, {"Content-Type": "image/jpeg"})[0], 403)
        self.assertIsNone(self.s3.head("incoming/0.jpg"))
        self.assertEqual(phone_put(url, pic, sent)[0], 200)
        self.assertEqual(self.s3.head("incoming/0.jpg")["etag"].strip('"'), hashlib.md5(pic).hexdigest())


if __name__ == "__main__":
    unittest.main()
