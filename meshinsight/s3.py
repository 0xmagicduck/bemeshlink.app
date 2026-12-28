"""A small S3 client for DigitalOcean Spaces, standard library only: Signature V4 for presigned
URLs (a client uploads straight to the bucket) and for the server's own HEAD, GET, PUT and DELETE.

Spaces signs with the datacenter slug as region (``ams3``) and accepts virtual-hosted
(``bucket.ams3.digitaloceanspaces.com``) and path-style addressing. The server never lists the
bucket: Spaces does not paginate ListObjectsV2, so every object key it hands out is recorded in
its own database and cleaned up from there.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import time
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import quote, urlsplit

ALGORITHM = "AWS4-HMAC-SHA256"
UNSIGNED = "UNSIGNED-PAYLOAD"
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
MAX_PRESIGN_S = 7 * 86400


class S3Error(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"{status}: {message}")
        self.status = status


def _enc(value: str, slash: bool = False) -> str:
    return quote(value, safe="-_.~/" if slash else "-_.~")


def amz_date(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def signing_key(secret: str, day: str, region: str, service: str = "s3") -> bytes:
    k = hmac.new(("AWS4" + secret).encode(), day.encode(), hashlib.sha256).digest()
    for part in (region, service, "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    return k


def canonical_request(method: str, path: str, query: dict, headers: dict, payload_hash: str) -> tuple[str, str]:
    """(canonical request, signed header list); ``headers`` are lower-case names."""
    q = "&".join(f"{_enc(k)}={_enc(str(v))}" for k, v in sorted(query.items()))
    names = sorted(headers)
    canon_headers = "".join(f"{k}:{' '.join(str(headers[k]).split())}\n" for k in names)
    signed = ";".join(names)
    return "\n".join([method, _enc(path, slash=True), q, canon_headers, signed, payload_hash]), signed


def signature(secret: str, date: str, region: str, canonical: str) -> str:
    scope = f"{date[:8]}/{region}/s3/aws4_request"
    to_sign = "\n".join([ALGORITHM, date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    return hmac.new(signing_key(secret, date[:8], region), to_sign.encode(), hashlib.sha256).hexdigest()


class S3:
    def __init__(self, endpoint: str, bucket: str, access_key: str, secret_key: str, region: str,
                 addressing: str = "virtual", timeout: float = 20.0):
        u = urlsplit(endpoint)
        if u.scheme not in ("https", "http") or not u.hostname:
            raise ValueError("endpoint must be an http(s) URL")
        if not bucket or not access_key or not secret_key:
            raise ValueError("bucket and both keys are required")
        if addressing not in ("virtual", "path"):
            raise ValueError("addressing is 'virtual' or 'path'")
        self.scheme, self.netloc = u.scheme, u.netloc
        self.bucket, self.access_key, self.secret_key, self.region = bucket, access_key, secret_key, region
        self.addressing, self.timeout = addressing, timeout

    # ------------------------------------------------------------------ addressing
    def host(self) -> str:
        return f"{self.bucket}.{self.netloc}" if self.addressing == "virtual" else self.netloc

    def path(self, key: str) -> str:
        key = key.lstrip("/")
        return f"/{key}" if self.addressing == "virtual" else f"/{self.bucket}/{key}"

    def origin(self) -> str:
        """What a browser connects to (for the page's Content-Security-Policy connect-src)."""
        return f"{self.scheme}://{self.host()}"

    # ------------------------------------------------------------------ presigning
    def presign(self, method: str, key: str, expires: int, headers: dict | None = None, now: float | None = None) -> str:
        """A URL valid ``expires`` seconds. Every header in ``headers`` is signed: the client must
        send exactly those values (a signed Content-Length pins the upload size)."""
        if not 1 <= expires <= MAX_PRESIGN_S:
            raise ValueError("expiry out of range")
        now = time.time() if now is None else now
        date = amz_date(now)
        hdrs = {k.lower(): str(v) for k, v in (headers or {}).items()}
        hdrs["host"] = self.host()
        signed = ";".join(sorted(hdrs))
        query = {"X-Amz-Algorithm": ALGORITHM,
                 "X-Amz-Credential": f"{self.access_key}/{date[:8]}/{self.region}/s3/aws4_request",
                 "X-Amz-Date": date, "X-Amz-Expires": str(int(expires)), "X-Amz-SignedHeaders": signed}
        canon, _ = canonical_request(method, self.path(key), query, hdrs, UNSIGNED)
        q = "&".join(f"{_enc(k)}={_enc(v)}" for k, v in sorted(query.items()))
        q += "&X-Amz-Signature=" + signature(self.secret_key, date, self.region, canon)
        return f"{self.scheme}://{self.host()}{_enc(self.path(key), slash=True)}?{q}"

    # ------------------------------------------------------------------ server requests
    def _connect(self):
        cls = HTTPSConnection if self.scheme == "https" else HTTPConnection
        return cls(self.host(), timeout=self.timeout)

    def request(self, method: str, key: str, body: bytes = b"", headers: dict | None = None, *,
                sink=None, max_bytes: int | None = None, now: float | None = None):
        """(status, headers {lower: value}, body bytes). With ``sink`` (a writable binary file), the
        body is streamed into it and at most ``max_bytes`` are accepted (S3Error 413 beyond)."""
        now = time.time() if now is None else now
        date = amz_date(now)
        payload = hashlib.sha256(body).hexdigest()
        hdrs = {k.lower(): str(v) for k, v in (headers or {}).items()}
        hdrs.update({"host": self.host(), "x-amz-date": date, "x-amz-content-sha256": payload})
        if body or method in ("PUT", "POST"):
            hdrs["content-length"] = str(len(body))
        canon, signed = canonical_request(method, self.path(key), {}, hdrs, payload)
        sig = signature(self.secret_key, date, self.region, canon)
        hdrs["authorization"] = (f"{ALGORITHM} Credential={self.access_key}/{date[:8]}/{self.region}/s3/aws4_request, "
                                 f"SignedHeaders={signed}, Signature={sig}")
        conn = self._connect()
        try:
            # A file goes in blocks, each with the whole timeout; http.client would give it once to all the bytes.
            conn.request(method, _enc(self.path(key), slash=True), body=io.BytesIO(body) if body else None,
                         headers={k: v for k, v in hdrs.items() if k != "host"} | {"Host": self.host()})
            resp = conn.getresponse()
            rh = {k.lower(): v for k, v in resp.getheaders()}
            if sink is None or resp.status != 200 or method == "HEAD":
                return resp.status, rh, resp.read() if method != "HEAD" else b""
            got = 0
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                got += len(chunk)
                if max_bytes is not None and got > max_bytes:
                    raise S3Error(413, "object larger than expected")
                sink.write(chunk)
            if got != int(rh.get("content-length", got)):       # http.client says nothing of a connection that broke
                raise S3Error(502, "the answer was cut short")
            return resp.status, rh, b""
        finally:
            conn.close()

    def head(self, key: str) -> dict | None:
        """{"size": bytes, "content_type": …, "etag": …} or None when the object does not exist."""
        status, h, _ = self.request("HEAD", key)
        if status == 404:
            return None
        if status != 200:
            raise S3Error(status, "HEAD failed")
        return {"size": int(h.get("content-length", -1)), "content_type": h.get("content-type"), "etag": h.get("etag")}

    def get_to(self, key: str, sink, max_bytes: int) -> int:
        """Stream an object into ``sink``; returns its size."""
        status, h, body = self.request("GET", key, sink=sink, max_bytes=max_bytes)
        if status != 200:
            raise S3Error(status, body[:200].decode("utf-8", "replace"))
        return int(h.get("content-length", -1))

    def put(self, key: str, body: bytes, content_type: str = "application/json"):
        status, _, resp = self.request("PUT", key, body, {"content-type": content_type})
        if status != 200:
            raise S3Error(status, resp[:200].decode("utf-8", "replace"))

    def delete(self, key: str) -> bool:
        status, _, resp = self.request("DELETE", key)
        if status not in (200, 204, 404):
            raise S3Error(status, resp[:200].decode("utf-8", "replace"))
        return status != 404
