"""Subscribe to a meshcoretomqtt-style broker (topic ``meshcore/<IATA>/<PUBKEY>/packets``).

This is how observers already publish to LetsMesh-style brokers, so any
community broker (or your own Mosquitto fed by your own observers) can feed
the store directly, with no analyzer in between. Requires ``paho-mqtt``.
"""
from __future__ import annotations

import json
import sys
import time
from queue import Empty, Full, Queue

from ..store import Store
from .common import ingest_record

DEFAULT_HOST = "mqtt.bemeshlink.app"


def run_mqtt(store: Store, host: str, port: int = 1883, topics: list[str] | None = None,
             username: str | None = None, password: str | None = None, tls: bool = False,
             duration_s: float | None = None, *, websocket_path: str | None = None,
             retention_days: float | None = None) -> int:
    try:
        import paho.mqtt.client as mqtt  # type: ignore
    except ImportError:
        raise SystemExit("paho-mqtt is not installed: pip install paho-mqtt")
    topics = topics or ["meshcore/+/+/packets"]
    pending = Queue(maxsize=4096)
    count = 0
    dropped = 0
    dirty = False

    def on_connect(client, userdata, flags, rc, *args):
        if rc != 0:
            print(f"[mqtt] connection refused by {host}: {rc}", file=sys.stderr)
            return
        client.subscribe([(topic, 1) for topic in topics])

    def on_subscribe(client, userdata, mid, results, *args):
        if any(getattr(result, "is_failure", False) or result == 128 for result in results):
            print(f"[mqtt] subscription refused by {host}: {results}", file=sys.stderr)
        else:
            print(f"[mqtt] subscribed on {host}: {topics}", file=sys.stderr)

    def on_message(client, userdata, msg):
        nonlocal dropped
        if msg.retain:
            return  # retained packets describe past traffic
        try:
            rec = json.loads(msg.payload)
        except (ValueError, RecursionError):
            return
        if not isinstance(rec, dict):
            return
        parts = msg.topic.split("/")
        default_obs = parts[2] if len(parts) >= 4 else None
        if len(parts) >= 4 and "iata" not in {k.lower() for k in rec}:
            rec["iata"] = parts[1]
        try:
            pending.put_nowait((rec, default_obs))
        except Full:
            dropped += 1
            if dropped == 1 or dropped % 1000 == 0:
                print(f"[mqtt] queue full, dropped {dropped} messages", file=sys.stderr)

    def consume(item):
        nonlocal count, dirty
        rec, observer = item
        if ingest_record(store, rec, f"mqtt:{host}", observer):
            count += 1
            dirty = True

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
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    client.connect_async(host, port, keepalive=30)
    deadline = None if duration_s is None else time.monotonic() + duration_s
    commit_interval = 0.25
    next_commit = time.monotonic() + commit_interval
    next_prune = time.monotonic() if retention_days is not None else float("inf")
    client.loop_start()
    try:
        while deadline is None or time.monotonic() < deadline:
            wake = next_commit if deadline is None else min(next_commit, deadline)
            try:
                consume(pending.get(timeout=max(0, wake - time.monotonic())))
            except Empty:
                pass
            now = time.monotonic()
            if now >= next_commit:
                if dirty:
                    store.commit()
                    dirty = False
                next_commit = now + commit_interval
            if now >= next_prune:
                store.prune(retention_days, preserve_latest=True, journal=True)
                next_prune = now + 3600
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()
        client.loop_stop()
        while not pending.empty():
            consume(pending.get_nowait())
        store.commit()
    return count
