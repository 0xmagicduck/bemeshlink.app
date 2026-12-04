"""Subscribe to a meshcoretomqtt-style broker (topic ``meshcore/<IATA>/<PUBKEY>/packets``).

This is how observers already publish to LetsMesh-style brokers, so any
community broker (or your own Mosquitto fed by your own observers) can feed
the store directly, with no analyzer in between. Requires ``paho-mqtt``.
"""
from __future__ import annotations

import json
import sys
import time
from queue import Empty, SimpleQueue

from ..store import Store
from .common import ingest_record


def run_mqtt(store: Store, host: str, port: int = 1883, topics: list[str] | None = None,
             username: str | None = None, password: str | None = None, tls: bool = False,
             duration_s: float | None = None) -> int:
    try:
        import paho.mqtt.client as mqtt  # type: ignore
    except ImportError:
        raise SystemExit("paho-mqtt is not installed: pip install paho-mqtt")
    topics = topics or ["meshcore/+/+/packets"]
    pending = SimpleQueue()
    count = 0

    def on_connect(client, userdata, flags, rc, *args):
        for t in topics:
            client.subscribe(t)
        print(f"[mqtt] connected rc={rc}, subscribed {topics}", file=sys.stderr)

    def on_message(client, userdata, msg):
        try:
            rec = json.loads(msg.payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return
        parts = msg.topic.split("/")
        default_obs = parts[2] if len(parts) >= 4 else None
        if isinstance(rec, dict):
            if len(parts) >= 4 and "iata" not in {k.lower() for k in rec}:
                rec["iata"] = parts[1]
            pending.put((rec, default_obs))

    def consume(item):
        nonlocal count
        rec, observer = item
        if ingest_record(store, rec, f"mqtt:{host}", observer):
            count += 1
            if count % 200 == 0:
                store.commit()

    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)  # paho >= 2
    except AttributeError:
        client = mqtt.Client()
    if username:
        client.username_pw_set(username, password)
    if tls:
        client.tls_set()
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(host, port, keepalive=60)
    deadline = None if duration_s is None else time.monotonic() + duration_s
    next_commit = time.monotonic() + 5
    client.loop_start()
    try:
        while deadline is None or time.monotonic() < deadline:
            wake = next_commit if deadline is None else min(next_commit, deadline)
            try:
                consume(pending.get(timeout=max(0, wake - time.monotonic())))
            except Empty:
                pass
            if time.monotonic() >= next_commit:
                store.commit()
                next_commit = time.monotonic() + 5
    except KeyboardInterrupt:
        pass
    finally:
        client.disconnect()
        client.loop_stop()
        while not pending.empty():
            consume(pending.get_nowait())
        store.commit()
    return count
