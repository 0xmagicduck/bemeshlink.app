"""Street scan pilot: Spaces signing, sessions and quotas, finalization, the queue, the worker,
retention, the HTTP doors, and MeshMapper ingestion left as it was.

Spaces is replaced by ``FakeSpaces``, a local HTTP server that checks Signature V4 the way S3
does (presigned query and Authorization header, expiry, every signed header, the body against
x-amz-checksum-sha256) and answers CORS preflights. The real bucket is not contacted.
"""
import base64
import hashlib
import hmac
import http.client
import json
import math
import os
import random
import socket
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import urllib.request
from urllib.parse import parse_qsl, unquote, urlsplit

from tests import nokey  # noqa: F401
from meshinsight import s3 as S3M
from meshinsight import scan as SC
from meshinsight import scanwork as SW
from meshinsight import wardrive as WD
from meshinsight.api import Snapshot, serve

KEY_ID, SECRET, REGION, BUCKET = "TESTKEYID0000", "test-secret-not-a-real-key", "ams3", "scan-test"
CENTER = (50.8503, 4.3517)
REGION_CFG = {"name": "Brussels", "lat": CENTER[0], "lon": CENTER[1], "radius_km": 18.0}
ORIGIN = (50.8990, 4.3800)          # near BE-BRU-ARB01
CORS_HEADERS = "content-md5, content-type, x-amz-acl"


# --------------------------------------------------------------------------- fake Spaces
class FakeSpaces:
    def __init__(self):
        self.objects, self.log = {}, []
        self.lock = threading.Lock()
        self.fail_get = 0               # answer 500 to that many GETs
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
                self._reply(200, obj[0], {"Content-Type": obj[1] or "binary/octet-stream"})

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


def offset(lat, lon, east_m, north_m):
    return lat + north_m / 110_574.0, lon + east_m / (111_320.0 * math.cos(math.radians(lat)))


def cfg(**over):
    o = {"enabled": True, "spaces": {"bucket": BUCKET, "endpoint": "http://unused", "region": REGION, "addressing": "path"},
         "lidar": False, "min_heading_span_deg": 25.0, "max_finalizing": 16, "poll_s": 0.05, **over}
    return {"region": REGION_CFG, "street_scan": o}


class Base(unittest.TestCase):
    CFG = {}

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.fake = FakeSpaces()
        self.addCleanup(self.fake.close)
        self.cfg = cfg(temp_dir=str(self.dir / "tmp"), **self.CFG)
        self.store = SC.ScanStore(self.dir / "scan.db")
        self.addCleanup(self.store.close)
        self.scan = SC.StreetScan(self.store, self.fake.client(), self.cfg, REGION_CFG)

    def start(self, client="198.51.100.7", now=None):
        status, body, _ = self.scan.start({"consent": SC.DEFAULTS["consent_version"], "accepted": True}, client, now=now)
        self.assertEqual(status, 201, body)
        return body["scan_id"], body["token"]

    def meta(self, idx, data, *, lat=None, lon=None, acc=None, heading=None, course=0.0, ts=None):
        if acc is None:
            acc = 4.0 + 0.3 * (idx % 4)          # a real GPS: the accuracy moves along the walk
        if lat is None:
            lat, lon = offset(*ORIGIN, 0.0, 5.0 * idx)
        if heading is None:
            heading = (0.0, 90.0, 180.0, 270.0)[idx % 4]
        return {"idx": idx, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "md5": hashlib.md5(data).hexdigest(),
                "type": "image/jpeg",
                "lat": lat, "lon": lon, "accuracy_m": acc, "ts_ms": round((ts or time.time()) * 1000) + idx * 2000,
                "heading": heading, "course": course}

    def upload(self, sid, token, pictures, metas=None, skip=()):
        metas = metas or [self.meta(i, d) for i, d in enumerate(pictures)]
        for start in range(0, len(metas), 6):
            status, body, _ = self.scan.presign(sid, token, {"images": metas[start:start + 6]})
            self.assertEqual(status, 200, body)
            for u in body["uploads"]:
                if u["idx"] in skip:
                    continue
                st, resp = phone_put(u["url"], pictures[u["idx"]], u["headers"])
                self.assertEqual(st, 200, resp)
        return metas

    def queued_scan(self, n=10, **kw):
        self._phones = getattr(self, "_phones", 0) + 1
        sid, token = self.start(f"192.0.2.{self._phones}")
        pics = [jpeg(seed=i) for i in range(n)]
        metas = [self.meta(i, p, **kw) for i, p in enumerate(pics)]
        self.upload(sid, token, pics, metas)
        status, body, _ = self.scan.finalize(sid, token, {"count": n})
        self.assertEqual(status, 202, body)
        return sid, token, pics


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
        c = S3M.S3("https://ams3.digitaloceanspaces.com", "brumesh-scan", "K", "S", "ams3")
        self.assertEqual(c.origin(), "https://brumesh-scan.ams3.digitaloceanspaces.com")
        url = c.presign("PUT", "street-scan/incoming/x/0000.jpg", 300,
                        {"Content-Type": "image/jpeg", "Content-Length": 123, "Content-MD5": "abc="})
        self.assertIn("X-Amz-SignedHeaders=content-length%3Bcontent-md5%3Bcontent-type%3Bhost", url)
        self.assertIn("%2Fams3%2Fs3%2Faws4_request", url)
        with self.assertRaises(ValueError):
            c.presign("PUT", "k", 8 * 86400)


# --------------------------------------------------------------------------- sessions
class TestSessions(Base):
    CFG = {"sessions_per_client_day": 3, "max_open_sessions": 5}

    def test_consent_is_required(self):
        status, body, _ = self.scan.start({"accepted": True}, "198.51.100.7")
        self.assertEqual(status, 400)
        status, _, _ = self.scan.start({"consent": SC.DEFAULTS["consent_version"], "accepted": False}, "198.51.100.7")
        self.assertEqual(status, 400)

    def test_daily_quota_per_client_and_open_sessions(self):
        for _ in range(3):
            self.start()
        status, body, headers = self.scan.start({"consent": SC.DEFAULTS["consent_version"], "accepted": True}, "198.51.100.7")
        self.assertEqual((status, body["error"]), (429, "daily_quota"))
        self.start("198.51.100.8")
        self.start("198.51.100.9")
        status, body, _ = self.scan.start({"consent": SC.DEFAULTS["consent_version"], "accepted": True}, "198.51.100.10")
        self.assertEqual((status, body["error"]), (503, "too_many_open_scans"))
        # the address is never stored, only a keyed daily hash
        rows = self.store.conn.execute("SELECT client_hash FROM scans").fetchall()
        self.assertTrue(all("198.51" not in r[0] for r in rows))

    def test_regional_instances_share_one_queue(self):
        # another dashboard (its own region, its own StreetScan) on the same scan.db
        liege = {"code": "be-wlg", "name": "Liège", "lat": 50.5, "lon": 5.6, "radius_km": 40.0}
        other = SC.StreetScan(SC.ScanStore(self.store.path), self.fake.client(), self.cfg, liege)
        self.addCleanup(other.store.conn.close)
        _, body, _ = other.start({"consent": SC.DEFAULTS["consent_version"], "accepted": True}, "198.51.100.20")
        self.assertEqual(self.store.scan(body["scan_id"])["region"], "be-wlg")
        # positions are checked against the instance's own region
        status, err, _ = other.presign(body["scan_id"], body["token"], {"images": [self.meta(0, jpeg())]})
        self.assertEqual((status, err["error"]), (400, "outside region"))
        # and the daily quota per person is shared by every instance
        for _ in range(2):
            self.start("198.51.100.20")
        self.assertEqual(self.scan.start({"consent": SC.DEFAULTS["consent_version"], "accepted": True}, "198.51.100.20")[0], 429)

    def test_a_queue_from_before_the_region_column_is_migrated(self):
        path = self.dir / "old.db"
        con = sqlite3.connect(path)
        con.executescript(SC.SCHEMA.replace(",\n    region TEXT\n", "\n"))
        con.execute("INSERT INTO scans(id, token_hash, client_hash, day, created, expires, state, consent)"
                    " VALUES ('old', 'h', 'c', '2026-12-07', 0, 1, 'queued', 'v')")
        con.commit()
        self.assertNotIn("region", {r[1] for r in con.execute("PRAGMA table_info(scans)")})
        con.close()
        store = SC.ScanStore(path)
        self.assertIsNone(store.scan("old")["region"])
        store.conn.close()

    def test_presign_validation(self):
        sid, token = self.start()
        pic = jpeg()
        big = {**self.meta(0, pic), "size": SC.DEFAULTS["max_image_bytes"] + 1}
        self.assertEqual(self.scan.presign(sid, token, {"images": [big]})[0], 413)
        far = self.meta(0, pic, lat=50.0, lon=5.5)
        self.assertEqual(self.scan.presign(sid, token, {"images": [far]})[1]["error"], "outside region")
        self.assertEqual(self.scan.presign(sid, token, {"images": [{**self.meta(0, pic), "sha256": "x" * 64}]})[0], 400)
        self.assertEqual(self.scan.presign(sid, token, {"images": [{**self.meta(0, pic), "md5": None}]})[1]["error"], "bad md5")
        late = self.meta(0, pic, ts=time.time() + 3600)
        self.assertEqual(self.scan.presign(sid, token, {"images": [late]})[1]["error"], "time outside the scan")
        status, body, _ = self.scan.presign(sid, token, {"images": [self.meta(0, pic)]})
        self.assertEqual(status, 200)
        self.assertEqual(body["uploads"][0]["headers"]["x-amz-acl"], "private")
        self.assertEqual(base64.b64decode(body["uploads"][0]["headers"]["Content-MD5"]), hashlib.md5(pic).digest())
        self.assertIn(f"/{BUCKET}/street-scan/incoming/{sid}/0000.jpg", body["uploads"][0]["url"])
        # the same picture again: a new URL (a retry); other content under the same index: refused
        self.assertEqual(self.scan.presign(sid, token, {"images": [self.meta(0, pic)]})[0], 200)
        self.assertEqual(self.scan.presign(sid, token, {"images": [self.meta(0, jpeg(seed=9))]})[0], 409)
        self.assertEqual(self.store.scan(sid)["images"], 1)

    def test_tokens_isolate_sessions(self):
        a, ta = self.start()
        b, tb = self.start("198.51.100.8")
        self.assertEqual(self.scan.presign(a, tb, {"images": [self.meta(0, jpeg())]})[0], 404)
        self.assertEqual(self.scan.status(b, ta)[0], 404)
        self.assertEqual(self.scan.finalize(a, "", {"count": 0})[0], 404)


class TestUploadsAndFinalize(Base):
    CFG = {"min_images": 2}

    def test_signed_size_checksum_and_expiry_are_enforced_by_the_bucket(self):
        sid, token = self.start()
        pic = jpeg()
        _, body, _ = self.scan.presign(sid, token, {"images": [self.meta(0, pic)]})
        u = body["uploads"][0]
        self.assertEqual(phone_put(u["url"], pic + b"extra", u["headers"])[0], 403)          # larger than signed
        self.assertEqual(phone_put(u["url"], pic[:-1] + b"\x00", u["headers"])[0], 400)    # same size, other bytes
        self.assertEqual(phone_put(u["url"], pic, {**u["headers"], "x-amz-acl": "public-read"})[0], 403)
        old = self.scan.s3.presign("PUT", self.scan.key(sid, 0), 300, {"Content-Type": "image/jpeg"}, now=time.time() - 600)
        self.assertEqual(phone_put(old, pic, {"Content-Type": "image/jpeg"})[0], 403)
        self.assertEqual(phone_put(u["url"], pic, u["headers"])[0], 200)

    def test_missing_and_truncated_objects_are_never_queued(self):
        sid, token = self.start()
        pics = [jpeg(seed=i) for i in range(4)]
        self.upload(sid, token, pics, skip={2})
        status, body, _ = self.scan.finalize(sid, token, {"count": 4})
        self.assertEqual((status, body["missing"], body["invalid"]), (409, [2], []))
        # an object that is not what was declared (a partial write): refused and deleted
        key = self.scan.key(sid, 2)
        self.fake.objects[key] = (pics[2][:1000], "image/jpeg")
        status, body, _ = self.scan.finalize(sid, token, {"count": 4})
        self.assertEqual((status, body["missing"], body["invalid"]), (409, [], [2]))
        self.assertNotIn(key, self.fake.objects)
        self.assertEqual(self.store.scan(sid)["state"], SC.RECEIVED)
        self.assertEqual(self.store.conn.execute("SELECT count(*) FROM scans WHERE state='queued'").fetchone()[0], 0)
        # same size, other bytes (Spaces would refuse it at upload; here written behind its back): the ETag tells
        self.fake.objects[key] = (pics[2][:-3] + b"\x00\x00\x00", "image/jpeg")
        status, body, _ = self.scan.finalize(sid, token, {"count": 4})
        self.assertEqual((status, body["invalid"]), (409, [2]))
        self.upload(sid, token, pics, skip={0, 1, 3})
        status, body, _ = self.scan.finalize(sid, token, {"count": 4})
        self.assertEqual((status, body["state"]), (202, SC.QUEUED))

    def test_count_and_minimum(self):
        sid, token = self.start()
        pics = [jpeg()]
        self.upload(sid, token, pics)
        self.assertEqual(self.scan.finalize(sid, token, {"count": 3})[1]["error"], "count_mismatch")
        self.assertEqual(self.scan.finalize(sid, token, {"count": 1})[0], 422)

    def test_finalizing_twice_or_at_once_queues_one_job(self):
        sid, token = self.start()
        pics = [jpeg(seed=i) for i in range(5)]
        self.upload(sid, token, pics)
        results = []
        barrier = threading.Barrier(10)

        def go():
            barrier.wait()
            results.append(self.scan.finalize(sid, token, {"count": 5})[:2])
        threads = [threading.Thread(target=go) for _ in range(10)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(s for s, _ in results), [200] * 9 + [202])
        self.assertTrue(all(b.get("duplicate") for s, b in results if s == 200))
        again = self.scan.finalize(sid, token, {"count": 5})
        self.assertEqual((again[0], again[1]["duplicate"], again[1]["state"]), (200, True, SC.QUEUED))
        n = self.store.conn.execute("SELECT count(*) FROM events WHERE scan_id=? AND kind='queued'", (sid,)).fetchone()[0]
        self.assertEqual(n, 1)
        self.assertEqual(self.scan.presign(sid, token, {"images": [self.meta(5, jpeg(seed=7))]})[0], 409)

    def test_concurrent_scans(self):
        out, errors = {}, []

        def phone(k):
            try:
                sid, token = self.start(f"203.0.113.{k}")
                pics = [jpeg(seed=100 * k + i) for i in range(6)]
                self.upload(sid, token, pics)
                out[k] = (sid, self.scan.finalize(sid, token, {"count": 6})[0])
            except Exception as exc:     # noqa: BLE001 - reported below
                errors.append(repr(exc))
        threads = [threading.Thread(target=phone, args=(k,)) for k in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertEqual(sorted(s for _, s in out.values()), [202] * 8)
        self.assertEqual(len({sid for sid, _ in out.values()}), 8)
        for sid, _ in out.values():
            keys = [k for k in self.fake.objects if f"/{sid}/" in k]
            self.assertEqual(len(keys), 6)
        self.assertEqual(self.store.counts(), {SC.QUEUED: 8})

    def test_queue_full_refuses_new_scans(self):
        self.scan.o["max_queued"] = 1
        self.queued_scan(2)
        status, body, headers = self.scan.start({"consent": SC.DEFAULTS["consent_version"], "accepted": True}, "198.51.100.9")
        self.assertEqual((status, body["error"], headers["Retry-After"]), (503, "queue_full", "600"))

    def test_cancel(self):
        sid, token = self.start()
        self.assertEqual(self.scan.cancel(sid, token)[1]["state"], SC.FAILED)
        self.assertEqual(self.scan.cancel(sid, token)[0], 409)


# --------------------------------------------------------------------------- queue
class TestQueue(Base):
    def test_claims_are_atomic_across_connections(self):
        ids = [self.queued_scan(4)[0] for _ in range(12)]
        other = SC.ScanStore(self.dir / "scan.db")       # a second process's connection
        self.addCleanup(other.close)
        got, lock = [], threading.Lock()

        def worker(store, name):
            while True:
                s = store.claim(name, time.time(), 60, 3)
                if s is None:
                    return
                with lock:
                    got.append(s["id"])
        threads = [threading.Thread(target=worker, args=(st, f"w{k}")) for k, st in enumerate([self.store, other] * 3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(got), sorted(ids))

    def test_lease_expiry_requeues_then_fails(self):
        sid = self.queued_scan(4)[0]
        now = time.time()
        for attempt in range(3):
            s = self.store.claim("crashing", now, 10, 3)
            self.assertEqual((s["id"], s["attempts"]), (sid, attempt + 1))
            now += 11                                         # the worker died: its lease runs out
        self.assertIsNone(self.store.claim("next", now, 10, 3))
        s = self.store.scan(sid)
        self.assertEqual((s["state"], s["error"]), (SC.FAILED, "too-many-attempts"))

    def test_only_the_lease_holder_records_a_result(self):
        sid = self.queued_scan(4)[0]
        now = time.time()
        self.store.claim("old", now, 10, 3)
        s = self.store.claim("new", now + 11, 10, 3)
        self.assertEqual(s["worker"], "new")
        self.assertFalse(self.store.finish(sid, "old", SC.DONE, {"verdict": "ok"}, None, now + 12))
        self.assertTrue(self.store.finish(sid, "new", SC.DONE, {"verdict": "ok"}, None, now + 12))


# --------------------------------------------------------------------------- worker
def tiff(w, h, values):
    """A little-endian, uncompressed float32 GeoTIFF with one strip, as the WCS returns it."""
    entries = [(256, 4, 1, w), (257, 4, 1, h), (258, 3, 1, 32), (259, 3, 1, 1), (273, 4, 1, 0), (278, 4, 1, h), (339, 3, 1, 3)]
    start = 8 + 2 + 12 * len(entries) + 4
    entries[4] = (273, 4, 1, start)
    ifd = struct.pack("<H", len(entries)) + b"".join(struct.pack("<HHII", *e) for e in entries) + struct.pack("<I", 0)
    return b"II*\x00" + struct.pack("<I", 8) + ifd + struct.pack(f"<{w * h}f", *values)


def street_wcs(origin, ground=50.0, buildings=((-20, -8, 12.0), (8, 20, 12.0))):
    """A street running north through ``origin``, between two rows of 12 m buildings (east-west
    extents in metres), on flat ground: the DHMV coverages as the WCS would answer."""
    calls = []

    def fetch(name, bbox, w, h):
        calls.append(name)
        west, south, east, north = bbox
        vals = []
        for r in range(h):
            for c in range(w):
                lon = west + (c + 0.5) * (east - west) / w
                x = (lon - origin[1]) * 111_320.0 * math.cos(math.radians(origin[0]))
                z = ground
                if name.endswith("DSM_1m"):
                    for x0, x1, hgt in buildings:
                        if x0 <= x <= x1:
                            z = ground + hgt
                vals.append(z)
        return tiff(w, h, vals)
    fetch.calls = calls
    return fetch


class TestWorker(Base):
    CFG = {"min_usable": 6, "min_path_m": 20.0}

    def worker(self, **kw):
        logs = []
        w = SW.Worker(self.store, self.scan.s3, self.cfg, log=logs.append, worker_id="w1", **kw)
        w.logs = logs
        w.sweep()
        return w

    def test_a_good_scan_is_done_and_leaves_nothing_behind(self):
        sid = self.queued_scan(10)[0]
        w = self.worker()
        self.assertEqual(w.run_once(), sid)
        s = self.store.scan(sid)
        self.assertEqual(s["state"], SC.DONE, w.logs)
        qc = json.loads(s["qc_json"])
        self.assertEqual((qc["usable"], qc["verdict"], qc["reconstruction"]["status"]), (10, "ok", "no-backend"))
        self.assertFalse(qc["reconstruction"]["reliable"])
        self.assertIn(f"street-scan/results/{sid}/qc.json", self.fake.objects)
        self.assertEqual(list((self.dir / "tmp").iterdir()), [])
        self.assertEqual(self.scan.status(sid, "x")[0], 404)

    def test_one_viewing_direction_or_imprecise_gps_means_rescan(self):
        sid = self.queued_scan(10, heading=0.0)[0]
        self.worker().run_once()
        qc = json.loads(self.store.scan(sid)["qc_json"])
        self.assertEqual((self.store.scan(sid)["state"], qc["reasons"]), (SC.RESCAN, ["single-angle"]))
        self.assertEqual(qc["reconstruction"]["status"], "insufficient-angles")
        sid = self.queued_scan(10, acc=40.0)[0]
        self.worker().run_once()
        qc = json.loads(self.store.scan(sid)["qc_json"])
        self.assertIn("gps-imprecise", qc["reasons"])
        self.assertEqual(qc["usable"], 0)

    def test_an_accuracy_that_never_moves_means_rescan(self):
        # what an iPhone sent before its GPS locked: 32 fixes, one accuracy value (14.2459 m) for two minutes
        sid = self.queued_scan(10, acc=6.0)[0]
        self.worker().run_once()
        qc = json.loads(self.store.scan(sid)["qc_json"])
        self.assertEqual((self.store.scan(sid)["state"], qc["reasons"]), (SC.RESCAN, ["gps-frozen"]))
        self.assertEqual(qc["usable"], 10)

    def test_unusable_pictures_are_set_aside(self):
        sid, token = self.start()
        pics = [jpeg(seed=i) for i in range(8)]
        pics[1] = jpeg(w=320, h=240, seed=1)                         # too small
        pics[2] = pics[2][:-2] + b"\x00\x00"                         # no end of image: truncated
        pics[3] = b"\x89PNG" + pics[3][4:]                           # not a JPEG
        pics[4] = jpeg(w=4000, h=3000, n=20000, seed=4)              # nearly no detail per pixel
        metas = [self.meta(i, p) for i, p in enumerate(pics)]
        metas[5]["lat"], metas[5]["lon"] = metas[4]["lat"], metas[4]["lon"]
        self.upload(sid, token, pics, metas)
        self.scan.finalize(sid, token, {"count": 8})
        self.worker().run_once()
        qc = json.loads(self.store.scan(sid)["qc_json"])
        self.assertEqual(qc["rejected"], {"too-small": 1, "truncated": 1, "not-jpeg": 1, "low-detail": 1})
        self.assertEqual(qc["usable"], 4)
        self.assertIn("too-few-usable", qc["reasons"])

    def test_checksum_mismatch_fails_without_retry(self):
        sid, _, pics = self.queued_scan(6)
        key = self.scan.key(sid, 3)
        corrupt = bytearray(pics[3])
        corrupt[500] ^= 1                          # replaced after finalization, same size
        self.fake.objects[key] = (bytes(corrupt), "image/jpeg")
        w = self.worker()
        w.run_once()
        s = self.store.scan(sid)
        self.assertEqual((s["state"], s["attempts"]), (SC.FAILED, 1))
        self.assertIn("checksum mismatch", s["error"])
        self.assertNotIn(f"street-scan/results/{sid}/qc.json", self.fake.objects)
        self.assertEqual(list((self.dir / "tmp").iterdir()), [])

    def test_storage_errors_are_retried_a_limited_number_of_times(self):
        sid = self.queued_scan(6)[0]
        self.fake.fail_get = 100
        w = self.worker()
        for attempt in (1, 2):
            w.run_once()
            s = self.store.scan(sid)
            self.assertEqual((s["state"], s["attempts"]), (SC.QUEUED, attempt))
            self.assertEqual(list((self.dir / "tmp").iterdir()), [])
        w.run_once()
        self.assertEqual(self.store.scan(sid)["state"], SC.FAILED)
        self.fake.fail_get = 0

    def test_resume_after_an_interruption(self):
        sid = self.queued_scan(10)[0]
        dead = self.store.claim("dead-worker", time.time() - 2000, 900, 3)     # claimed, then the machine stopped
        self.assertEqual(dead["id"], sid)
        leftover = self.dir / "tmp" / f"scan-{sid[:8]}-crash"
        leftover.mkdir(parents=True)
        (leftover / "0000.jpg").write_bytes(b"partial")
        w = SW.Worker(self.store, self.scan.s3, self.cfg, log=lambda m: None, worker_id="w2")
        self.assertEqual(w.loop(once=True), sid)
        self.assertFalse(leftover.exists())
        s = self.store.scan(sid)
        self.assertEqual((s["state"], s["attempts"]), (SC.DONE, 2))
        kinds = [r[0] for r in self.store.conn.execute("SELECT kind FROM events WHERE scan_id=? ORDER BY id", (sid,))]
        self.assertEqual(kinds, ["received", "queued", "claimed", "requeued", "claimed", "done"])

    def test_disk_cap_puts_the_scan_back_without_an_attempt(self):
        sid = self.queued_scan(6)[0]
        w = self.worker()
        w.o["temp_cap_bytes"] = 1000
        self.assertIsNone(w.run_once())
        s = self.store.scan(sid)
        self.assertEqual((s["state"], s["attempts"]), (SC.QUEUED, 0))

    def test_one_worker_at_a_time(self):
        with SW._Lock(str(self.store.path) + ".worker.lock", blocking=False):
            with self.assertRaises(BlockingIOError):
                SW.Worker(self.store, self.scan.s3, self.cfg, log=lambda m: None).loop(once=True)

    def test_external_reconstruction_runs_under_the_gpu_lock(self):
        script = self.dir / "recon.py"
        script.write_text("import json, sys, os\n"
                          "work, pos, out = sys.argv[1:4]\n"
                          "n = len([f for f in os.listdir(work) if f.endswith('.jpg')])\n"
                          "json.dump({'reliable': False, 'pictures': n, 'positions': len(json.load(open(pos)))}, open(out, 'w'))\n")
        lock = self.dir / "gpu.lock"
        os.environ["MESHINSIGHT_GPU_LOCK"] = str(lock)
        self.addCleanup(os.environ.pop, "MESHINSIGHT_GPU_LOCK", None)
        self.cfg["street_scan"]["reconstruct_cmd"] = [sys.executable, str(script)]
        sid = self.queued_scan(10)[0]
        w = self.worker()
        w.run_once()
        qc = json.loads(self.store.scan(sid)["qc_json"])
        self.assertEqual(qc["reconstruction"]["status"], "ok")
        self.assertNotIn("result", qc["reconstruction"])
        self.assertFalse(qc["reconstruction"]["reliable"])
        # no blur report: nothing viewable leaves the worker
        self.assertEqual(qc["view"]["status"], "not-published")
        self.assertEqual(self.store.artifacts(sid), [])
        self.assertTrue(lock.exists())
        self.cfg["street_scan"]["reconstruct_cmd"] = [sys.executable, "-c", "raise SystemExit(3)"]
        sid = self.queued_scan(10)[0]
        self.worker().run_once()
        self.assertEqual(json.loads(self.store.scan(sid)["qc_json"])["reconstruction"]["status"], "backend-failed")

    def test_reconstruction_may_take_the_gpu_lock_itself(self):
        # the command exits 0 only if it can take the lock at once: the worker must not hold it
        script = self.dir / "probe.py"
        script.write_text("import fcntl, json, os, sys\n"
                          "fh = open(os.environ['MESHINSIGHT_GPU_LOCK'], 'a+')\n"
                          "try:\n    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
                          "except OSError:\n    sys.exit(3)\n"
                          "json.dump({'reliable': False}, open(sys.argv[3], 'w'))\n")
        os.environ["MESHINSIGHT_GPU_LOCK"] = str(self.dir / "gpu.lock")
        self.addCleanup(os.environ.pop, "MESHINSIGHT_GPU_LOCK", None)
        self.cfg["street_scan"]["reconstruct_cmd"] = [sys.executable, str(script)]
        status = {}
        for own in (False, True):
            self.cfg["street_scan"]["reconstruct_locks_gpu"] = own
            sid = self.queued_scan(10)[0]
            self.worker().run_once()
            status[own] = json.loads(self.store.scan(sid)["qc_json"])["reconstruction"]["status"]
        self.assertEqual(status, {False: "backend-failed", True: "ok"})

    def test_capture_side_reaches_the_page(self):
        self.assertEqual(self.scan.public_config()["capture_max_side"], 2560)

    FAKE_RECON = (
        "import json, os, shutil, sys\n"
        "work, pos, out = sys.argv[1:4]\n"
        "mode = os.environ.get('FAKE_RECON', 'ok')\n"
        "names = sorted(f for f in os.listdir(work) if f.endswith('.jpg'))\n"
        "os.makedirs(os.path.join(work, 'blurred')); os.makedirs(os.path.join(work, 'recon'))\n"
        "for n in names: shutil.copy(os.path.join(work, n), os.path.join(work, 'blurred', n))\n"
        "open(os.path.join(work, 'recon', 'scene.splat'), 'wb').write(bytes(32 * 50))\n"
        "open(os.path.join(work, 'recon', 'cameras.json'), 'w').write(json.dumps({'cameras': []}))\n"
        "skip = names[0]\n"
        "privacy = {'tool': 'egoblur-gen2', 'images': [{'name': n, 'ok': n != skip} for n in names]}\n"
        "arts = [{'path': 'blurred/' + n, 'kind': 'photo', 'idx': int(n[:4])} for n in names]\n"
        "arts += [{'path': 'recon/scene.splat', 'kind': 'splat'}, {'path': 'recon/cameras.json', 'kind': 'cameras'},\n"
        "         {'path': 'blurred/../' + names[1], 'kind': 'photo', 'idx': 1}, {'path': names[2], 'kind': 'photo', 'idx': 2},\n"
        "         {'path': 'recon/database.db', 'kind': 'db'}]\n"
        "if mode == 'no-privacy': privacy = None\n"
        "json.dump({'status': 'ok', 'reliable': True, 'privacy': privacy, 'artifacts': arts,\n"
        "           'metrics': {'images': len(names), 'registered': len(names) - 1},\n"
        "           'compute': {'where': 'modal', 'gpu': 'NVIDIA L40S'}, 'profile': 'hd'}, open(out, 'w'))\n")

    def recon_worker(self, mode="ok"):
        script = self.dir / "fake_recon.py"
        script.write_text(self.FAKE_RECON)
        os.environ["FAKE_RECON"] = mode
        self.addCleanup(os.environ.pop, "FAKE_RECON", None)
        os.environ["MESHINSIGHT_GPU_LOCK"] = str(self.dir / "gpu.lock")
        self.addCleanup(os.environ.pop, "MESHINSIGHT_GPU_LOCK", None)
        self.cfg["street_scan"]["reconstruct_cmd"] = [sys.executable, str(script)]
        return self.worker()

    def test_only_blurred_copies_and_the_scene_are_published(self):
        sid = self.queued_scan(10)[0]
        self.recon_worker().run_once()
        qc = json.loads(self.store.scan(sid)["qc_json"])
        self.assertEqual(qc["view"], {"status": "published", "photos": 9, "splat": True})
        # the backend's word is not enough on its own: the worker never calls a scene reliable for a turned-down walk
        self.assertTrue(qc["reconstruction"]["reliable"])
        self.assertEqual(qc["reconstruction"]["metrics"]["registered"], 9)
        self.assertEqual(qc["reconstruction"]["privacy"], "egoblur-gen2")
        self.assertEqual((qc["reconstruction"]["compute"]["where"], qc["reconstruction"]["profile"]), ("modal", "hd"))
        arts = self.store.artifacts(sid)
        keys = {a["key"] for a in arts}
        view = f"street-scan/view/{sid}/"
        # 9 photos (the one EgoBlur did not process is dropped), the splat and the cameras; no traversal, no database
        self.assertEqual(sorted(a["kind"] for a in arts), ["cameras"] + ["photo"] * 9 + ["splat"])
        self.assertTrue(all(k.startswith(view) for k in keys), keys)
        self.assertNotIn(view + "blurred/0000.jpg", keys)
        self.assertFalse(any("database" in k or ".." in k for k in keys))
        self.assertTrue(keys <= set(self.fake.objects))
        # reprocessing replaces the set and deletes what is no longer listed
        self.fake.objects[view + "blurred/0009.jpg.old"] = (b"x", "image/jpeg")
        self.store.set_artifacts(sid, [*({"key": k, "kind": "photo", "size": 1} for k in keys),
                                       {"key": view + "blurred/0009.jpg.old", "kind": "photo", "size": 1}], time.time())
        self.assertTrue(self.store.requeue(sid, time.time()))
        self.recon_worker().run_once()
        self.assertNotIn(view + "blurred/0009.jpg.old", self.fake.objects)
        self.assertEqual(len(self.store.artifacts(sid)), 11)

    def test_a_walk_turned_down_is_never_reliable_even_if_the_backend_says_so(self):
        sid = self.queued_scan(10, heading=0.0)[0]
        self.recon_worker().run_once()
        rec = json.loads(self.store.scan(sid)["qc_json"])["reconstruction"]
        self.assertEqual((rec["reliable"], rec["limited_by"]), (False, "insufficient-angles"))

    def test_no_blur_report_no_publication(self):
        sid = self.queued_scan(10)[0]
        self.recon_worker("no-privacy").run_once()
        self.assertEqual(json.loads(self.store.scan(sid)["qc_json"])["view"]["status"], "not-published")
        self.assertEqual(self.store.artifacts(sid), [])
        self.assertFalse(any("/view/" in k for k in self.fake.objects))

    def test_lidar_reference_geometry(self):
        fetch = street_wcs(ORIGIN)
        self.cfg["street_scan"]["lidar"] = True
        # the repeater 100 m east, behind the eastern row; then 300 m up the street, in the open
        self.cfg["street_scan"]["target"] = {"name": "east", **dict(zip(("lat", "lon"), offset(*ORIGIN, 100.0, 30.0))), "height_m": 15.0}
        sid = self.queued_scan(10)[0]
        self.worker(fetch=fetch).run_once()
        lidar = json.loads(self.store.scan(sid)["qc_json"])["lidar"]
        self.assertEqual(lidar["status"], "ok", lidar)
        self.assertEqual(sorted(set(fetch.calls)), ["DHMVII_DSM_1m", "DHMVII_DTM_1m"])
        p = lidar["points"][3]
        self.assertAlmostEqual(p["street"]["width_m"], 16.0, delta=1.5)
        self.assertAlmostEqual(p["street"]["right"]["height_m"], 12.0, delta=0.1)
        self.assertFalse(p["to_target"]["line_of_sight"])
        self.assertGreater(p["to_target"]["obstruction_m"], 8.0)
        self.assertEqual(lidar["summary"]["line_of_sight_share"], 0.0)
        north = dict(zip(("lat", "lon"), offset(*ORIGIN, 0.0, 300.0)))
        out = SW.lidar_features([{**SC.DEFAULTS, "idx": 0, "lat": ORIGIN[0], "lon": ORIGIN[1], "course": 0.0}],
                                {"name": "north", **north, "height_m": 15.0}, fetch=street_wcs(ORIGIN))
        self.assertTrue(out["points"][0]["to_target"]["line_of_sight"])

    def test_far_target_gives_street_geometry_only(self):
        fetch = street_wcs(ORIGIN)
        self.cfg["street_scan"]["lidar"] = True
        self.cfg["street_scan"]["target"] = {"name": "far", **dict(zip(("lat", "lon"), offset(*ORIGIN, 9000.0, 0.0))), "height_m": 15.0}
        sid = self.queued_scan(10)[0]
        self.worker(fetch=fetch).run_once()
        lidar = json.loads(self.store.scan(sid)["qc_json"])["lidar"]
        self.assertEqual(lidar["status"], "ok", lidar)
        self.assertIsNone(lidar["target"])
        self.assertIsNone(lidar["points"][3]["to_target"])
        self.assertAlmostEqual(lidar["points"][3]["street"]["width_m"], 16.0, delta=1.5)
        self.assertIsNone(lidar["summary"]["line_of_sight_share"])

    def test_lidar_outage_keeps_the_quality_report(self):
        def down(*a):
            raise OSError("WCS unreachable")
        self.cfg["street_scan"]["lidar"] = True
        sid = self.queued_scan(10)[0]
        self.worker(fetch=down).run_once()
        s = self.store.scan(sid)
        self.assertEqual((s["state"], json.loads(s["qc_json"])["lidar"]["status"]), (SC.DONE, "unavailable"))

    def test_pings_are_matched_by_position_and_by_time_only_when_synchronised(self):
        wd = WD.WardriveStore(self.dir / "wardrive.db")
        self.addCleanup(wd.close)
        t0 = time.time()
        near = offset(*ORIGIN, 3.0, 10.0)
        far = offset(*ORIGIN, 400.0, 10.0)
        items = [{"type": "TX", "lat": near[0], "lon": near[1], "timestamp": t0 - 3 * 86400, "heard_repeats": "4E(5.25)"},
                 {"type": "TX", "lat": near[0], "lon": near[1], "timestamp": t0 + 4, "heard_repeats": "None"},
                 {"type": "TX", "lat": far[0], "lon": far[1], "timestamp": t0, "heard_repeats": "4E(1.0)"}]
        self.assertEqual(wd.add(items, contributor="brumesh", via="custom", now=t0 + 10)["accepted"], 3)
        sid, token, _ = self.queued_scan(10)
        self.scan.clock(sid, token, {"offset_s": 0.0, "rtt_s": 0.3})
        self.worker(wardrive_db=self.dir / "wardrive.db").run_once()
        pings = json.loads(self.store.scan(sid)["qc_json"])["pings"]
        self.assertEqual((pings["by"], pings["pings"], pings["answered"], pings["unanswered"]), ("position", 2, 1, 1))
        self.assertNotIn("contributor", json.dumps(pings))
        usable = [{"idx": 0, "lat": near[0], "lon": near[1], "ts": t0}]
        samples = WD.load(self.dir / "wardrive.db", ORIGIN, 2.0, t0 - 10 * 86400, t0 + 100)
        timed = SW.match_pings(usable, samples, 25.0, time_window_s=30.0)
        self.assertEqual((timed["by"], timed["pings"], timed["unanswered"]), ("position+time", 1, 1))


# --------------------------------------------------------------------------- retention
class TestCleanup(Base):
    def test_abandoned_uploads_and_retention(self):
        a, ta = self.start(now=time.time() - 4000)                      # never finalized, expired
        pics = [jpeg(seed=i) for i in range(3)]
        for i, p in enumerate(pics):
            self.fake.objects[self.scan.key(a, i)] = (p, "image/jpeg")
            self.store.conn.execute("INSERT INTO images(scan_id, idx, key, size, sha256, lat, lon, accuracy_m, ts)"
                                    " VALUES (?,?,?,?,?,?,?,?,?)", (a, i, self.scan.key(a, i), len(p), "0" * 64, *ORIGIN, 4, 0))
        old = self.queued_scan(10)[0]
        recent = self.queued_scan(10)[0]
        w = SW.Worker(self.store, self.scan.s3, self.cfg, log=lambda m: None, worker_id="w")
        w.run_once()
        w.run_once()
        self.store.conn.execute("UPDATE scans SET created=created-8*86400, finished=finished-200*86400 WHERE id=?", (old,))
        out = SW.cleanup(self.store, self.scan.s3, self.cfg, log=lambda m: None)
        self.assertEqual((out["abandoned"], out["purged_scans"], out["deleted_objects"], out["results_deleted"]), (1, 2, 13, 1))
        self.assertEqual(self.store.scan(a)["state"], SC.FAILED)
        left = sorted(k for k in self.fake.objects)
        self.assertTrue(all(f"/{recent}/" in k for k in left), left)
        self.assertEqual(len(left), 11)                                  # 10 originals and the result of the recent scan
        self.assertEqual(SW.cleanup(self.store, self.scan.s3, self.cfg)["deleted_objects"], 0)

    def test_blurred_copies_follow_the_results_retention_and_originals_bound_reprocessing(self):
        sid = self.queued_scan(10)[0]
        SW.Worker(self.store, self.scan.s3, self.cfg, log=lambda m: None, worker_id="w").run_once()
        view = f"street-scan/view/{sid}/"
        rows = [{"key": view + "blurred/0001.jpg", "kind": "photo", "idx": 1, "size": 3},
                {"key": view + "recon/scene.splat", "kind": "splat", "size": 3}]
        for r in rows:
            self.fake.objects[r["key"]] = (b"abc", "application/octet-stream")
        self.store.set_artifacts(sid, rows, time.time() - 30 * 86400)
        # originals go after 7 days: the blurred copies stay, reprocessing is no longer possible
        self.store.conn.execute("UPDATE scans SET created=created-8*86400 WHERE id=?", (sid,))
        SW.cleanup(self.store, self.scan.s3, self.cfg, log=lambda m: None)
        self.assertEqual(len(self.store.artifacts(sid)), 2)
        self.assertFalse(self.store.requeue(sid, time.time()))
        self.assertEqual(self.scan.admin_requeue(sid)[0], 409)
        # 180 days after publication they go too
        self.store.conn.execute("UPDATE artifacts SET created=created-151*86400 WHERE scan_id=?", (sid,))
        out = SW.cleanup(self.store, self.scan.s3, self.cfg, log=lambda m: None)
        self.assertEqual(out["view_deleted"], 2)
        self.assertEqual(self.store.artifacts(sid), [])
        self.assertFalse(any(k.startswith(view) for k in self.fake.objects))

    def test_the_walk_goes_only_when_configured_and_after_the_originals(self):
        sid = self.queued_scan(10)[0]
        SW.Worker(self.store, self.scan.s3, self.cfg, log=lambda m: None, worker_id="w").run_once()
        self.store.conn.execute("UPDATE scans SET created=created-200*86400, finished=finished-200*86400, device='browser' WHERE id=?", (sid,))
        aged = {**self.cfg, "street_scan": {**self.cfg["street_scan"], "positions_retention_days": 180}}
        with patch.object(self.store, "to_purge", return_value=[]):         # the originals are still there: their keys too
            SW.cleanup(self.store, self.scan.s3, aged, log=lambda m: None)
        self.assertEqual(len(self.store.images(sid)), 10)
        SW.cleanup(self.store, self.scan.s3, self.cfg, log=lambda m: None)
        self.assertEqual(len(self.store.images(sid)), 10)
        self.assertEqual(SW.cleanup(self.store, self.scan.s3, aged, log=lambda m: None)["positions_deleted"], 10)
        self.assertEqual((self.store.images(sid), self.store.scan(sid)["device"], self.store.scan(sid)["client_hash"]), ([], None, ""))
        self.assertEqual(self.scan.admin_scans()[1]["scans"][0]["path"], [])
        self.assertEqual(self.scan.admin_scan(sid)[0], 200)

    def test_failed_deletions_are_retried(self):
        sid, token = self.start(now=time.time() - 4000)
        self.store.conn.execute("INSERT INTO images(scan_id, idx, key, size, sha256, lat, lon, accuracy_m, ts) VALUES (?,?,?,?,?,?,?,?,?)",
                                (sid, 0, self.scan.key(sid, 0), 10, "0" * 64, *ORIGIN, 4, 0))
        broken = S3M.S3(self.fake.endpoint, BUCKET, KEY_ID, "wrong-secret", REGION, addressing="path", timeout=5)
        self.assertEqual(SW.cleanup(self.store, broken, self.cfg, log=lambda m: None)["errors"], 1)
        self.assertIsNone(self.store.scan(sid)["purged"])
        self.assertEqual(SW.cleanup(self.store, self.scan.s3, self.cfg)["purged_scans"], 1)


# --------------------------------------------------------------------------- the gate
class TestHoldout(unittest.TestCase):
    def test_only_held_out_points_scored_by_both_models_count(self):
        rnd = random.Random(3)
        pts = []
        for _ in range(80):
            y = int(rnd.random() < 0.85)
            pts.append({"y": y, "p_model": 0.3, "p_corrected": 0.85, "held_out": True})
        train = [{"y": 0, "p_model": 0.1, "p_corrected": 0.99, "held_out": False}] * 100
        out = SW.holdout(pts + train + [{"y": 1, "p_model": 0.5, "held_out": True}])
        self.assertEqual(out["n"], 80)
        self.assertTrue(out["improved"])
        self.assertLess(out["ci95"][1], 0)
        self.assertFalse(SW.holdout(pts[:10])["improved"])
        self.assertEqual(SW.holdout(train)["reason"], "no-held-out-points")
        worse = [{**p, "p_corrected": 0.2} for p in pts]
        self.assertEqual(SW.holdout(worse)["reason"], "no-gain")


# --------------------------------------------------------------------------- candidate segments
class TestCandidates(unittest.TestCase):
    class P:
        def xy(self, lat, lon):
            return (lon - CENTER[1]) * 70.0, (lat - CENTER[0]) * 111.0

        def ll(self, x, y):
            return CENTER[0] + y / 111.0, CENTER[1] + x / 70.0

    def pings(self, who_days, n=12, y=0, p=0.9):
        out = []
        for k in range(n):
            g = type("G", (), {})()
            g.lat, g.lon, g.ext = ORIGIN[0] + k * 1e-5, ORIGIN[1], False
            g.who, g.day = who_days[k % len(who_days)]
            out.append((g, (y, p, 1.0)))
        return out

    def test_contradictions_need_several_people_and_days(self):
        o = WD.DEFAULTS
        many = self.pings([("a", 1), ("b", 2)])
        out = WD.candidates([g for g, _ in many], [q for _, q in many], self.P(), o)
        self.assertEqual(len(out["rows"]), 1)
        row = out["rows"][0]
        self.assertEqual((row["attempts"], row["answered"], row["unanswered"], row["direction"]), (12, 0, 12, "worse"))
        self.assertEqual(set(row), {"lat", "lon", "attempts", "answered", "unanswered", "measured_share", "predicted_share",
                                    "direction", "z"})
        one = self.pings([("a", 1), ("a", 2)])
        out = WD.candidates([g for g, _ in one], [q for _, q in one], self.P(), o)
        self.assertEqual((out["rows"], out["withheld"]), ([], 1))
        agree = self.pings([("a", 1), ("b", 2)], y=1)
        self.assertEqual(WD.candidates([g for g, _ in agree], [q for _, q in agree], self.P(), o)["rows"], [])

    def test_off_unless_the_pilot_is_on(self):
        from meshinsight.analysis import Analyzer
        an = Analyzer.__new__(Analyzer)
        an.cfg = {"wardrive": {}}
        self.assertFalse(an._wardrive_cfg()["candidates"])
        an.cfg = {"wardrive": {}, "street_scan": {"enabled": True}}
        self.assertTrue(an._wardrive_cfg()["candidates"])


# --------------------------------------------------------------------------- HTTP, and MeshMapper untouched
class TestHTTP(Base):
    def setUp(self):
        super().setUp()
        (self.dir / "report.json").write_text(json.dumps({"meta": {"generated": 1, "computed_at": 1, "region": {"name": "B"}},
                                                          "wardrive": {"ok": False}}))
        self.wd = WD.WardriveStore(self.dir / "wardrive.db")
        self.addCleanup(self.wd.close)
        wardrive = WD.Wardrive(self.wd, {}, {"code": "BRU", "lat": CENTER[0], "lon": CENTER[1], "radius_km": 200}, public_keys=["brumesh"])
        self.port = self.serve(wardrive=wardrive, scan=self.scan)

    def serve(self, **kw):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        threading.Thread(target=serve, args=(Snapshot(self.dir / "report.json"), "127.0.0.1", port),
                         kwargs={"public_origin": "https://brumesh.example", **kw}, daemon=True).start()
        for _ in range(200):
            try:
                socket.create_connection(("127.0.0.1", port), 0.1).close()
                return port
            except OSError:
                time.sleep(0.02)
        raise RuntimeError("server did not start")

    def request(self, method, path, body=None, headers=None, port=None):
        c = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=10)
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, path, data, {"Content-Type": "application/json", **(headers or {})})
        r = c.getresponse()
        out = r.status, dict(r.getheaders()), r.read()
        c.close()
        return out

    def test_page_and_a_whole_scan_over_http(self):
        status, headers, page = self.request("GET", "/scan.html")
        self.assertEqual(status, 200)
        self.assertIn(f"connect-src 'self' {self.fake.endpoint}", headers["Content-Security-Policy"])
        self.assertIn("camera=(self)", headers["Permissions-Policy"])
        self.assertIn("Démarrer".encode(), page)
        self.assertEqual(self.request("GET", "/scan.en.html")[0], 200)
        status, _, body = self.request("GET", "/api/v1/scan")
        self.assertEqual(json.loads(body)["states"], list(SC.STATES))
        status, _, body = self.request("POST", "/api/v1/scan/sessions", {"consent": SC.DEFAULTS["consent_version"], "accepted": True})
        self.assertEqual(status, 201)
        s = json.loads(body)
        auth = {"Authorization": "Bearer " + s["token"]}
        base = f"/api/v1/scan/sessions/{s['scan_id']}"
        self.assertEqual(json.loads(self.request("POST", base + "/clock", {"offset_s": 0.1, "rtt_s": 0.2}, auth)[2])["synced"], True)
        pics = [jpeg(seed=i) for i in range(5)]
        status, _, body = self.request("POST", base + "/presign", {"images": [self.meta(i, p) for i, p in enumerate(pics)]}, auth)
        self.assertEqual(status, 200, body)
        for u in json.loads(body)["uploads"]:
            self.assertEqual(phone_put(u["url"], pics[u["idx"]], u["headers"])[0], 200)
        status, _, body = self.request("POST", base + "/finalize", {"count": 5}, auth)
        self.assertEqual((status, json.loads(body)["state"]), (202, "queued"))
        status, _, body = self.request("GET", base, headers=auth)
        self.assertEqual((status, json.loads(body)["state"]), (200, "queued"))
        self.assertEqual(self.request("GET", base)[0], 404)                       # no token
        self.assertEqual(self.request("POST", "/api/v1/scan/sessions", {"consent": "x"},
                                      {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.request("DELETE", base, headers=auth)[0], 200)

    def test_private_viewer_needs_the_admin_token(self):
        # without --scan-admin: no viewer page, no admin route
        self.assertEqual(self.request("GET", "/scan-viewer.html")[0], 404)
        self.assertEqual(self.request("GET", "/api/v1/scan/admin/scans")[0], 404)
        admin = SC.StreetScan(self.store, self.fake.client(), self.cfg, REGION_CFG)
        admin.admin_token = "t" * 40
        port = self.serve(scan=admin)
        status, headers, page = self.request("GET", "/scan-viewer.html", port=port)
        self.assertEqual(status, 200)
        csp = headers["Content-Security-Policy"]
        self.assertIn(f"img-src 'self' data: blob: https://tile.openstreetmap.org {self.fake.endpoint}", csp)
        self.assertIn("worker-src blob:", csp)
        self.assertEqual(headers["X-Robots-Tag"], "noindex")
        self.assertIn(b"sv-app", page)
        for bad in ({}, {"Authorization": "Bearer " + "t" * 39}, {"Authorization": "Bearer " + "u" * 40}):
            self.assertEqual(self.request("GET", "/api/v1/scan/admin/scans", headers=bad, port=port)[0], 401)
        # a scan token is not an admin token
        sid, token = self.start()
        self.assertEqual(self.request("GET", "/api/v1/scan/admin/scans", headers={"Authorization": "Bearer " + token}, port=port)[0], 401)
        # a processed walk with blurred copies
        done = self.queued_scan(10)[0]
        SW.Worker(self.store, self.scan.s3, self.cfg, log=lambda m: None, worker_id="w").run_once()
        view = f"street-scan/view/{done}/"
        self.store.set_artifacts(done, [{"key": view + "blurred/0003.jpg", "kind": "photo", "idx": 3, "size": 3},
                                        {"key": view + "recon/scene.splat", "kind": "splat", "size": 3},
                                        {"key": f"street-scan/incoming/{done}/0003.jpg", "kind": "photo", "idx": 3, "size": 3}],
                                 time.time())
        auth = {"Authorization": "Bearer " + "t" * 40}
        status, _, body = self.request("GET", "/api/v1/scan/admin/scans", headers=auth, port=port)
        scans = json.loads(body)["scans"]
        self.assertEqual((status, [s["id"] for s in scans]), (200, [done]))
        self.assertEqual((scans[0]["splat"], len(scans[0]["path"]), scans[0]["originals_kept"]), (True, 10, True))
        status, _, body = self.request("GET", f"/api/v1/scan/admin/scans/{done}", headers=auth, port=port)
        one = json.loads(body)
        self.assertEqual(status, 200)
        # links to the view prefix only: an original is never signed, even if listed by mistake
        urls = [p["url"] for p in one["photos"]] + [one["splat"]]
        self.assertEqual(len(one["photos"]), 1)
        self.assertTrue(all(f"/view/{done}/" in u and "X-Amz-Signature=" in u for u in urls), urls)
        self.assertFalse(any("/incoming/" in u for u in urls))
        self.assertAlmostEqual(one["photos"][0]["lat"], self.store.images(done)[3]["lat"])
        # the signed link really opens the blurred copy, and only for a few minutes
        self.fake.objects[view + "blurred/0003.jpg"] = (b"blurred", "image/jpeg")
        self.assertEqual(urllib.request.urlopen(one["photos"][0]["url"], timeout=5).read(), b"blurred")
        self.assertIn("X-Amz-Expires=900", one["photos"][0]["url"])
        # requeue from the viewer
        status, _, body = self.request("POST", f"/api/v1/scan/admin/scans/{done}/requeue", body={}, port=port,
                                       headers={**auth, "Origin": "https://brumesh.example"})
        self.assertEqual((status, json.loads(body)["state"]), (202, SC.QUEUED))
        self.assertEqual(self.request("GET", "/api/v1/scan/admin/scans/nope", headers=auth, port=port)[0], 404)

    def test_disabled_by_default(self):
        port = self.serve()
        self.assertEqual(self.request("GET", "/scan.html", port=port)[0], 404)
        self.assertEqual(self.request("POST", "/api/v1/scan/sessions", {}, port=port)[0], 404)
        self.assertFalse(SC.settings({})["enabled"])
        from meshinsight.config import DEFAULT_CONFIG
        self.assertFalse(SC.settings(DEFAULT_CONFIG)["enabled"])
        with self.assertRaises(ValueError):
            SC.from_config(self.dir / "x.db", DEFAULT_CONFIG)

    def test_meshmapper_ingestion_is_unchanged_while_a_finalize_waits_on_storage(self):
        sid, token = self.start()
        pics = [jpeg(seed=i) for i in range(5)]
        self.upload(sid, token, pics)
        self.fake.head_delay = 0.5                                                # Spaces answers slowly
        done = []
        t = threading.Thread(target=lambda: done.append(self.request(
            "POST", f"/api/v1/scan/sessions/{sid}/finalize", {"count": 5}, {"Authorization": "Bearer " + token})))
        t.start()
        time.sleep(0.2)
        item = {"type": "TX", "lat": 50.85, "lon": 4.35, "timestamp": int(time.time()) - 5, "heard_repeats": "4E(12.25)"}
        t0 = time.monotonic()
        status, headers, body = self.request("POST", "/api/v1/wardrive", {"data": [item]}, {"X-API-Key": "brumesh"})
        elapsed = time.monotonic() - t0
        self.assertEqual((status, json.loads(body)["accepted"]), (200, 1))
        self.assertEqual(headers["Access-Control-Allow-Origin"], "*")
        self.assertLess(elapsed, 1.0)
        self.assertTrue(t.is_alive())                                            # the finalize is still checking objects
        t.join()
        self.assertEqual(done[0][0], 202)
        # each store keeps to its own file
        self.assertEqual({r[0] for r in self.wd.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")},
                         {"samples", "hears", "sessions"})
        self.assertEqual(self.wd.conn.execute("SELECT count(*) FROM samples").fetchone()[0], 1)
        self.assertNotIn("samples", {r[0] for r in self.store.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")})


if __name__ == "__main__":
    unittest.main()
