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
from .belgium import REGIONS

STALE_AFTER = 7200
PUSH_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com",
              "push.apple.com", "wns2-par02p.notify.windows.com"}
FAILING = ("likely-down", "down")
NEWS_S = 86400.0         # an outage declared longer ago is no news for someone who just subscribed
MAX_LINES = 3            # of one notification that tells several alerts at once
# followed repeaters ride inside the subscription body, capped at 4 KB by the API
WATCH_LIMIT = 40


def failing_repeaters(report, region=True):
    """Repeaters out of service (or probably so), most important first: regional ones for the
    mesh alerts, every listed one for watches (a repeater the instance cannot place still counts)."""
    return sorted((n for n in report["nodes"] if (n.get("region") or not region) and n.get("status") in FAILING
                   and n.get("basis") == "packets" and isinstance(n.get("pk"), str)),
                  key=lambda n: (-n.get("importance", 0), n["pk"]))


def key_outages(report):
    """The outages worth a notice to everyone: key repeaters (top quarter by importance, as
    analysis.insights) whose outage shows within a day, declared on two runs in a row (the node's
    ``outage_start``, history.py) and less than a day ago."""
    reg = [n for n in report["nodes"] if n.get("region") and isinstance(n.get("pk"), str)]
    imps = sorted(n.get("importance", 0) for n in reg if n.get("status") != "retired")
    cut = imps[(len(imps) - 1) * 3 // 4] if imps else 0
    since = report["meta"]["generated"] - NEWS_S

    def fresh(n):
        if "outage_start" not in n:        # a report written before the field
            return (n.get("gap_h") or 0) <= NEWS_S / 3600
        return n["outage_start"] is not None and n["outage_start"] >= since
    return [n for n in failing_repeaters(report) if n.get("importance", 0) >= cut and n.get("measurable", True) and fresh(n)]


def alert_snapshot(report):
    meta = report["meta"]
    last = meta.get("last_reception", meta["generated"]) if meta["counts"]["observations"] else None
    # One alert per repeater, with an id that is its own: a reader is told of an outage once, not
    # each time another repeater of a list changes state.
    alerts = [{"id": "down:" + n["pk"], "view": "repeaters", "pk": n["pk"],
               **{lang: watch_message(n, lang) for lang in ("fr", "en", "nl")}} for n in key_outages(report)]
    score = report["score"]["value"]
    if score is not None and score < 55:
        alerts.append({"id": "low-score", "view": "overview",
                       "fr": f"Le score réseau est sous 55/100 ({score:g}).",
                       "en": f"The mesh score is below 55/100 ({score:g}).",
                       "nl": f"De meshscore ligt onder 55/100 ({score:g})."})
    now = report["score"].get("now") or {}
    if drop := report["score"].get("alert"):
        alerts.append({"id": "score-now", "view": "overview",
                       "fr": f"L’état du réseau se dégrade : {now['value']:g}/100, habituellement {drop['baseline']:g}.",
                       "en": f"The state of the mesh is dropping: {now['value']:g}/100, usually {drop['baseline']:g}.",
                       "nl": f"De toestand van de mesh verslechtert: {now['value']:g}/100, gewoonlijk {drop['baseline']:g}."})
    # one alert per province: a joint one would be told again each time another province joins or leaves
    for code, v in (report.get("traffic", {}).get("areas") or {}).items():
        if v["low"]:
            name, share = REGIONS[code], f"{v['ratio'] * 100:.0f}"
            alerts.append({"id": "flow:" + code, "view": "regions",
                           "fr": f"Trafic à {share} % de son niveau habituel · {name['fr']}.",
                           "en": f"Traffic in {name['en']} is at {share}% of its usual level.",
                           "nl": f"Verkeer op {share}% van het gewone niveau · {name['nl']}."})
    # an area's score below its usual level by more than its noise (health.alarm, set by persist)
    for code, area in (report.get("areas") or {}).items():
        if drop := area.get("alert"):
            alerts.append({"id": "area:" + code, "view": "regions",
                           "fr": f"Santé en baisse · {area['name_fr']} : {area['value']:g}/100, habituellement {drop['baseline']:g}.",
                           "en": f"Health dropping · {area['name']}: {area['value']:g}/100, usually {drop['baseline']:g}.",
                           "nl": f"Gezondheid daalt · {area.get('name_nl', area['name'])}: {area['value']:g}/100, gewoonlijk {drop['baseline']:g}."})
    # compact per-repeater state for watched repeaters when the dashboard polls locally
    # (only measured ones: the file is fetched every minute)
    states = {n["pk"]: [n.get("status"), n.get("gap_h")] for n in report["nodes"]
              if (n.get("region") or n.get("basis") == "packets") and isinstance(n.get("pk"), str)}
    return {"last_reception": last, "stale_after": STALE_AFTER, "alerts": alerts,
            "repeaters": states,
            # so that an app names the outage without asking the API about the repeater it follows; only
            # those out now: every name would add 30 % to a file fetched every minute
            "names": {n["pk"]: (n.get("name") or n["pk"][:8])[:64] for n in report["nodes"]
                      if n.get("status") in FAILING and n.get("pk") in states},
            "stale": {"id": "stale", "view": "overview", "fr": "Aucune réception récente du réseau.",
                      "en": "No recent mesh reception.", "nl": "Geen recente ontvangst van de mesh."}}


def _ago(hours, lang):
    if hours is None:
        return "—"
    if hours < 1 / 60:
        return "<1 min"
    if hours < 1:
        return f"{hours * 60:.0f} min"
    if hours < 48:
        text = f"{hours:.1f} h"
    else:
        text = f"{hours / 24:.1f}{' j' if lang == 'fr' else ' d'}"
    return text.replace(".", ",") if lang in ("fr", "nl") else text


def watch_message(node, lang):
    name = node["name"][:64]
    if lang == "fr":
        label = "est en panne" if node["status"] == "down" else "est probablement en panne"
        return f"{name} {label} (silence depuis {_ago(node.get('gap_h'), lang)})."
    if lang == "nl":
        label = "is uitgevallen" if node["status"] == "down" else "is waarschijnlijk uitgevallen"
        return f"{name} {label} (stil sinds {_ago(node.get('gap_h'), lang)})."
    label = "is down" if node["status"] == "down" else "is probably down"
    return f"{name} {label} (silent for {_ago(node.get('gap_h'), lang)})."


def recovery_message(node, lang):
    name = node["name"][:64]
    return {"fr": f"{name} est de nouveau en service.", "nl": f"{name} is weer in dienst."}.get(lang, f"{name} is back up.")


def notice_body(alerts, lang):
    """The text of one notification: the first alerts, then how many more."""
    lines = [a.get(lang, a["en"]) for a in alerts[:MAX_LINES]]
    if more := len(alerts) - MAX_LINES if len(alerts) > MAX_LINES else 0:
        lines.append({"fr": f"et {more} de plus", "nl": f"en nog {more}"}.get(lang, f"and {more} more"))
    return "\n".join(lines)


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


def _watch_list(value):
    """Public keys the subscriber follows, or None when the client leaves them unchanged.

    Older dashboard pages re-post their subscription without "watch": keeping the stored
    list then (rather than wiping it) keeps their watched repeaters across the upgrade."""
    if "watch" not in value:
        return None
    watch = value["watch"]
    if not isinstance(watch, list) or len(watch) > WATCH_LIMIT:
        raise APIError(400, "Invalid watched repeaters")
    for pk in watch:
        if not isinstance(pk, str) or not re.fullmatch(r"[0-9a-fA-F]{2,128}", pk):
            raise APIError(400, "Invalid watched repeaters")
    return sorted(set(watch))


SCHEMA = """CREATE TABLE IF NOT EXISTS subscriptions
    (endpoint TEXT PRIMARY KEY, credentials TEXT NOT NULL, lang TEXT NOT NULL, seen TEXT NOT NULL,
     watch TEXT NOT NULL DEFAULT '[]');"""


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
                # upgrades from a subscription table without watched repeaters
                columns = {row[1] for row in db.execute("PRAGMA table_info(subscriptions)")}
                if "watch" not in columns:
                    db.execute("ALTER TABLE subscriptions ADD COLUMN watch TEXT NOT NULL DEFAULT '[]'")
        else:
            try:
                with closing(self.connect()) as db, db:
                    db.execute("ALTER TABLE subscriptions ADD COLUMN IF NOT EXISTS watch TEXT NOT NULL DEFAULT '[]'")
            except database.errors():
                # a working table that already has the column needs no migration; anything
                # else (unreachable database, missing table) must still fail loudly
                with closing(self.connect()) as db:
                    db.execute("SELECT watch FROM subscriptions LIMIT 0")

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
                return
            report = snapshot.read()
            general = [a["id"] for a in active_alerts(alert_snapshot(report), time.time())]
            failing = {n["pk"] for n in failing_repeaters(report, region=False)}
            watch = _watch_list(value)
            lang = value.get("lang") if value.get("lang") in ("en", "nl") else "fr"
            row = db.execute("SELECT seen, watch FROM subscriptions WHERE endpoint=? AND credentials=?",
                             (endpoint, encoded)).fetchone()
            if row is None:
                if db.execute("SELECT 1 FROM subscriptions WHERE endpoint=?", (endpoint,)).fetchone():
                    return  # same endpoint but other credentials: leave the stored subscription alone
                seen = general + ["watch:" + pk for pk in (watch or []) if pk in failing]
                db.execute("INSERT INTO subscriptions VALUES (?, ?, ?, ?, ?)",
                           (endpoint, encoded, lang, json.dumps(seen), json.dumps(watch or [])))
            else:
                # newly watched repeaters that are already down count as seen: only the next
                # outage notifies, like a subscription opened in the middle of an outage
                seen = set(json.loads(row[0]))
                stored = json.loads(row[1] or "[]")
                effective = stored if watch is None else watch
                seen |= {"watch:" + pk for pk in effective if pk in failing}
                db.execute("""UPDATE subscriptions SET lang=?, seen=?, watch=?
                    WHERE endpoint=? AND credentials=?""",
                           (lang, json.dumps(sorted(seen)), json.dumps(effective), endpoint, encoded))

    def publish(self, report, now):
        alerts = active_alerts(alert_snapshot(report), now)
        active = [a["id"] for a in alerts]
        failing = {n["pk"]: n for n in failing_repeaters(report, region=False)}
        nodes = {n["pk"]: n for n in report["nodes"] if isinstance(n.get("pk"), str)}
        with closing(self.connect()) as db:
            rows = db.execute("SELECT endpoint, credentials, lang, seen, watch FROM subscriptions").fetchall()
            for endpoint, credentials, lang, previous, stored_watch in rows:
                seen = set(json.loads(previous))
                try:
                    watch = json.loads(stored_watch or "[]")
                except ValueError:
                    watch = []
                if not isinstance(watch, list):
                    watch = []
                # a watched repeater has its own notice below
                pending = [a for a in alerts if a["id"] not in seen and a.get("pk") not in watch]
                if pending:
                    payload = {"body": notice_body(pending, lang), "tag": "mesh",
                               "view": pending[0]["view"], "lang": lang}
                    result = self.send(json.loads(credentials), payload)
                    if result == "expired":
                        with db:
                            db.execute("DELETE FROM subscriptions WHERE endpoint=? AND credentials=?", (endpoint, credentials))
                        continue
                    if result != "sent":
                        continue
                    seen |= {a["id"] for a in pending}
                expired = False
                for pk in watch:
                    # "watch:pk" stays in seen from the outage notice until the recovery notice
                    node, down = failing.get(pk), "watch:" + pk in seen
                    if node is not None and not down:
                        body = watch_message(node, lang)
                    elif node is None and down and nodes.get(pk, {}).get("status") == "up":
                        node = nodes[pk]
                        body = recovery_message(node, lang)
                    else:
                        continue
                    payload = {"title": node["name"][:64], "body": body,
                               "tag": "mesh-" + pk[:16], "view": "node", "node": pk, "lang": lang}
                    result = self.send(json.loads(credentials), payload)
                    if result == "expired":
                        with db:
                            db.execute("DELETE FROM subscriptions WHERE endpoint=? AND credentials=?", (endpoint, credentials))
                        expired = True
                        break
                    if result != "sent":
                        break  # the rest is retried at the next publish
                    seen ^= {"watch:" + pk}  # toggle: the outage notice marks it, the recovery clears it
                if expired:
                    continue
                # an outage stays seen while the repeater is uncertain or missing: one notice each way
                current = (set(active) | {"watch:" + pk for pk in watch if "watch:" + pk in seen}
                           | {i for i in seen if i.startswith("down:") and nodes.get(i[5:], {}).get("status") != "up"})
                if current != set(json.loads(previous)):
                    with db:
                        db.execute("UPDATE subscriptions SET seen=? WHERE endpoint=? AND credentials=? AND seen=?",
                                   (json.dumps(sorted(current)), endpoint, credentials, previous))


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
