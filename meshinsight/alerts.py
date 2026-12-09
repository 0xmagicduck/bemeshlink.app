"""Shared mesh alert rules and optional Web Push delivery."""
from __future__ import annotations

import base64
import binascii
import json
import re
import sqlite3
import time
from contextlib import closing
from urllib.parse import urlsplit

from . import database
from .api import APIError, json_bytes

STALE_AFTER = 7200
PUSH_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com",
              "push.apple.com", "wns2-par02p.notify.windows.com"}


def alert_snapshot(report):
    meta = report["meta"]
    last = meta.get("last_reception", meta["generated"]) if meta["counts"]["observations"] else None
    failing = sorted((n for n in report["nodes"] if n["region"] and n["status"] in ("likely-down", "down")
                      and n.get("basis") == "packets"), key=lambda n: (-n["importance"], n["pk"]))
    alerts = []
    if failing:
        names = ", ".join(n["name"][:64] for n in failing[:3])
        count = len(failing)
        alerts.append({"id": "repeaters:" + ",".join(sorted(n["pk"] for n in failing)), "view": "repeaters",
                       "fr": f"Pannes possibles ({count}) · {names}", "en": f"Possible repeater outages ({count}) · {names}"})
    score = report["score"]["value"]
    if score is not None and score < 55:
        alerts.append({"id": "low-score", "view": "overview",
                       "fr": f"Le score réseau est sous 55/100 ({score:g}).",
                       "en": f"The mesh score is below 55/100 ({score:g})."})
    return {"last_reception": last, "stale_after": STALE_AFTER, "alerts": alerts,
            "stale": {"id": "stale", "view": "overview", "fr": "Aucune réception récente du réseau.",
                      "en": "No recent mesh reception."}}


def active_alerts(snapshot, now):
    last = snapshot["last_reception"]
    return [snapshot["stale"]] if last is None or now - last > snapshot["stale_after"] else snapshot["alerts"]


def _valid_key(value, size):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value) or len(value) > 100:
        return False
    try:
        key = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        return len(key) == size and (size != 65 or key[0] == 4)
    except (ValueError, binascii.Error):
        return False


def _subscription(value):
    keys = value.get("keys")
    endpoint = value.get("endpoint")
    if not isinstance(keys, dict) or not isinstance(endpoint, str) or len(endpoint) > 2048:
        raise APIError(400, "Invalid push subscription")
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ""
        allowed = host in PUSH_HOSTS or host.endswith(".notify.windows.com") or host.endswith(".push.apple.com")
        if (url.scheme != "https" or not allowed or url.port not in (443, None) or url.username
                or url.password or url.fragment or not url.path.startswith("/") or re.search(r"\s", endpoint)):
            raise ValueError
        if not _valid_key(keys.get("auth"), 16) or not _valid_key(keys.get("p256dh"), 65):
            raise ValueError
    except ValueError:
        raise APIError(400, "Invalid or unsupported push subscription") from None
    return endpoint, {"endpoint": endpoint, "keys": {"auth": keys["auth"], "p256dh": keys["p256dh"]}}


SCHEMA = """CREATE TABLE IF NOT EXISTS subscriptions
    (endpoint TEXT PRIMARY KEY, credentials TEXT NOT NULL, lang TEXT NOT NULL, seen TEXT NOT NULL);"""


class Push:
    def __init__(self, path, origin, public_key, send):
        if not _valid_key(public_key, 65):
            raise ValueError("Invalid VAPID public key")
        origins = frozenset((origin,) if isinstance(origin, str) else origin)
        if not origins:
            raise ValueError("At least one push origin is required")
        for value in origins:
            url = urlsplit(value)
            if url.scheme not in ("https", "http") or not url.netloc or url.path or url.query or url.fragment:
                raise ValueError("Push origin must be an origin such as https://mesh.example.org")
        self.path, self.origins, self.public_key, self.send = path, origins, public_key, send
        self.schema = database.schema_for(path)
        if not self.schema:
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self.connect()) as db, db:
                db.execute(SCHEMA)

    def connect(self):
        if self.schema:
            return database.Postgres(self.schema)
        return sqlite3.connect(self.path)

    def change(self, value, snapshot, delete=False):
        endpoint, credentials = _subscription(value)
        encoded = json_bytes(credentials).decode()
        with closing(self.connect()) as db, db:
            if delete:
                db.execute("DELETE FROM subscriptions WHERE endpoint=? AND credentials=?", (endpoint, encoded))
            else:
                lang = "en" if value.get("lang") == "en" else "fr"
                seen = json.dumps([a["id"] for a in active_alerts(alert_snapshot(snapshot.read()), time.time())])
                db.execute("""INSERT INTO subscriptions VALUES (?, ?, ?, ?)
                    ON CONFLICT(endpoint) DO UPDATE SET lang=excluded.lang
                    WHERE subscriptions.credentials=excluded.credentials""", (endpoint, encoded, lang, seen))

    def publish(self, report, now):
        alerts = active_alerts(alert_snapshot(report), now)
        active = [a["id"] for a in alerts]
        with closing(self.connect()) as db:
            rows = db.execute("SELECT endpoint, credentials, lang, seen FROM subscriptions").fetchall()
            for endpoint, credentials, lang, previous in rows:
                seen = set(json.loads(previous))
                pending = [a for a in alerts if a["id"] not in seen]
                if pending:
                    payload = {"body": "\n".join(a[lang] for a in pending), "tag": "mesh",
                               "view": pending[0]["view"], "lang": lang}
                    result = self.send(json.loads(credentials), payload)
                    if result == "expired":
                        with db:
                            db.execute("DELETE FROM subscriptions WHERE endpoint=? AND credentials=?", (endpoint, credentials))
                        continue
                    if result != "sent":
                        continue
                if seen != set(active):
                    with db:
                        db.execute("UPDATE subscriptions SET seen=? WHERE endpoint=? AND credentials=? AND seen=?",
                                   (json.dumps(active), endpoint, credentials, previous))


def generate_vapid(path):
    import os
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(private)
    return base64.urlsafe_b64encode(public).decode().rstrip("=")


def web_push_sender(private_key, subject):
    import requests
    from pywebpush import WebPushException, webpush

    class NoRedirects(requests.Session):
        def post(self, url, *args, **kwargs):
            return super().post(url, *args, **kwargs, allow_redirects=False)

    def send(subscription, message):
        try:
            with NoRedirects() as session:
                webpush(subscription, data=json_bytes(message).decode(), vapid_private_key=private_key,
                        vapid_claims={"sub": subject}, ttl=3600, timeout=8, requests_session=session)
            return "sent"
        except WebPushException as exc:
            if exc.response is not None and exc.response.status_code in (404, 410):
                return "expired"
            return "retry"
        except (requests.RequestException, ValueError):
            return "retry"
    return send
