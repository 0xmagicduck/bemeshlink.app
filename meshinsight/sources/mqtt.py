"""Subscribe to a meshcoretomqtt-style broker (topic ``meshcore/<IATA>/<PUBKEY>/packets``).

This is how observers already publish to LetsMesh-style brokers, so any
community broker (or your own Mosquitto fed by your own observers) can feed
the store directly, with no analyzer in between. Requires ``paho-mqtt``.

``MqttStream`` is one subscription: the network thread fills a bounded queue,
the owner of the store drains it. ``run_mqtt`` is the ``mqtt`` command (one
broker into one store); the ``live`` collector drains the ``mqtt`` entries of
the config between its polls (``streams_from_config``).
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter
from queue import Empty, Full, Queue

from ..store import Store
from .common import ingest_record

DEFAULT_HOST = "mqtt.bemeshlink.app"
KEY = re.compile(r"[0-9a-fA-F]{64}")
# the public packet topics only: never brumesh/private/# (the private observers pilot), never a whole broker
TOPIC = re.compile(r"meshcore/[^/#]+/[^/#]+/packets")
IDENTITY = ("observer", "observer_id", "origin_id")


def _log(line: str):
    print(f"[mqtt] {line}", file=sys.stderr)


class MqttStream:
    """``analytical``: the receptions count in the analyses, so the topic must carry a full public key.
    ``exclude``: observer keys (lower case) never taken, the private observers pilot's."""

    def __init__(self, host: str, port: int = 1883, topics: list[str] | None = None, username: str | None = None,
                 password: str | None = None, tls: bool = False, *, websocket_path: str | None = None,
                 name: str | None = None, pending: Queue | None = None, analytical: bool = False, exclude=()):
        try:
            import paho.mqtt.client as mqtt  # type: ignore
        except ImportError:
            raise SystemExit("paho-mqtt is not installed: pip install paho-mqtt")
        self.host, self.port = host, port
        self.topics = topics or ["meshcore/+/+/packets"]
        self.name = name or f"mqtt:{host}"
        self.pending = Queue(maxsize=4096) if pending is None else pending
        self.analytical, self.exclude = analytical, frozenset(exclude)
        self.dropped = 0
        self.stats, self.refused_clocks = Counter(), Counter()
        self.logged_at = time.monotonic()
        transport = "websockets" if websocket_path else "tcp"
        try:
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, transport=transport)
        except AttributeError:
            client = mqtt.Client(transport=transport)
        if websocket_path:
            client.ws_set_options(path=websocket_path)
        if username:
            client.username_pw_set(username, password)
        if tls:
            client.tls_set()
        client.on_connect = self.on_connect
        client.on_subscribe = self.on_subscribe
        client.on_message = self.on_message
        self.client = client

    def start(self):
        # connect_async + loop_start: the thread retries by itself, a broker that is down at start included
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()

    def stop(self):
        self.client.disconnect()
        self.client.loop_stop()

    # ------------------------------------------------------------------ network thread
    def on_connect(self, client, userdata, flags, rc, *args):
        if rc != 0:
            _log(f"connection refused by {self.host}: {rc}")
            return
        client.subscribe([(topic, 1) for topic in self.topics])

    def on_subscribe(self, client, userdata, mid, results, *args):
        if any(getattr(result, "is_failure", False) or result == 128 for result in results):
            _log(f"subscription refused by {self.host}: {results}")
        else:
            _log(f"subscribed on {self.host}: {self.topics}")

    def on_message(self, client, userdata, msg):
        received = time.time()      # now, not when the queue is drained: it replaces a wrong observer clock
        if msg.retain:
            return  # retained packets describe past traffic
        try:
            rec = json.loads(msg.payload)
        except (ValueError, RecursionError):
            return
        if not isinstance(rec, dict):
            return
        parts = msg.topic.split("/")
        observer = parts[2].lower() if len(parts) >= 4 else None
        if observer is not None:
            # The broker's ACL ties an account to its own topic: the topic says who heard the packet, never the payload.
            claimed = next((v for k, v in rec.items() if k.lower() == "origin_id" and v), None)
            if claimed is not None and str(claimed).lower() != observer:
                return
            rec = {k: v for k, v in rec.items() if k.lower() not in IDENTITY}
            if "iata" not in {k.lower() for k in rec}:
                rec["iata"] = parts[1]
        if self.analytical and not (observer and KEY.fullmatch(observer)) or observer in self.exclude:
            return
        try:
            self.pending.put_nowait((self, rec, observer, received))
        except Full:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 1000 == 0:
                _log(f"queue full, dropped {self.dropped} messages of {self.host}")

    # ------------------------------------------------------------------ store's thread
    def consume(self, store: Store, item) -> bool:
        _stream, rec, observer, received = item
        refused = self.stats["refused_clock"]
        ok = ingest_record(store, rec, self.name, observer, received, self.stats)
        if self.stats["refused_clock"] > refused:
            self.refused_clocks[observer] += 1
            if (n := self.refused_clocks[observer]) == 1 or n % 1000 == 0:
                _log(f"{str(observer)[:16]}: clock refused, arrival time used ({n} receptions)")
        return ok

    def log_stats(self, store: Store, every_s: float = 60.0):
        """The source's row in ``ingest_stats``, at most one a minute: a poll of CoreScope writes the same."""
        if self.stats["packets"] and time.monotonic() - self.logged_at >= every_s:
            store.log_ingest(self.name, self.stats["packets"], self.stats["observations"], self.stats["new_packets"],
                             self.stats["errors"], 0)
            self.stats.clear()
            self.logged_at = time.monotonic()


def streams_from_config(sources: list[dict], pending: Queue, exclude=()) -> list[MqttStream]:
    """The enabled ``mqtt`` entries of the config, all feeding one queue. An unusable entry is reported and
    left out: a wrong setting must not stop the other sources."""
    streams = []
    for src in sources:
        if src.get("type") != "mqtt":
            continue
        host = src.get("host")
        try:
            topics = src.get("topics") or ["meshcore/+/+/packets"]
            if not isinstance(host, str) or not host:
                raise ValueError("host is required")
            if not isinstance(topics, list) or not all(isinstance(t, str) and TOPIC.fullmatch(t) for t in topics):
                raise ValueError("topics must read meshcore/<IATA or +>/<public key or +>/packets")
            tls, path = bool(src.get("tls")), src.get("websocket_path")
            port = int(src.get("port") or (443 if path and tls else 8883 if tls else 1883))
            username = src.get("username") or os.environ.get(src.get("username_env") or "")
            password = os.environ.get(src.get("password_env") or "")
            if src.get("password_env") and not password:
                raise ValueError(f"{src['password_env']} is not set")
            streams.append(MqttStream(host, port, topics, username, password, tls, websocket_path=path,
                                      name=source_name(src), pending=pending, analytical=True, exclude=exclude))
        except (SystemExit, ValueError, TypeError, OSError) as exc:
            _log(f"source {host} left out: {exc}")
    return streams


def source_name(src: dict) -> str:
    """The name of a config entry in the store. The live feed tells MQTT rows by their ``mqtt:`` prefix."""
    name = str(src.get("name") or src["host"])
    return name if name.startswith("mqtt:") else f"mqtt:{name}"


def drain(store: Store, pending: Queue, until: float, batch: int = 500, commit_s: float = 0.25) -> Counter:
    """Ingest what the streams receive until ``until`` (monotonic), at least one pass over what already
    waits, committing at most ``commit_s`` after a reception. Returns the receptions offered per source."""
    taken, seen, dirty, commit_at = Counter(), 0, 0, float("inf")
    while True:
        now = time.monotonic()
        try:
            item = pending.get(timeout=min(until, commit_at) - now) if min(until, commit_at) > now else pending.get_nowait()
        except Empty:
            item = None
        seen += item is not None
        if item is not None and item[0].consume(store, item):
            taken[item[0].name] += 1
            dirty += 1
            commit_at = min(commit_at, now + commit_s)
        now = time.monotonic()
        done = now >= until and (item is None or seen >= batch)
        if dirty and (done or now >= commit_at or dirty >= batch):
            store.commit()
            dirty, commit_at = 0, float("inf")
        if done:
            return taken


def run_mqtt(store: Store, host: str, port: int = 1883, topics: list[str] | None = None,
             username: str | None = None, password: str | None = None, tls: bool = False,
             duration_s: float | None = None, *, websocket_path: str | None = None,
             retention_days: float | None = None) -> int:
    stream = MqttStream(host, port, topics, username, password, tls, websocket_path=websocket_path)
    count = 0
    deadline = float("inf") if duration_s is None else time.monotonic() + duration_s
    next_prune = time.monotonic() if retention_days is not None else float("inf")
    stream.start()
    try:
        while time.monotonic() < deadline:
            count += sum(drain(store, stream.pending, min(deadline, time.monotonic() + 1)).values())
            if time.monotonic() >= next_prune:
                store.prune(retention_days, preserve_latest=True, journal=True)
                next_prune = time.monotonic() + 3600
    except KeyboardInterrupt:
        pass
    finally:
        stream.stop()
        while not stream.pending.empty():
            count += stream.consume(store, stream.pending.get_nowait())
        store.commit()
    return count
