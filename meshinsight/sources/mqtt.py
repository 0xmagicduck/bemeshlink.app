"""Subscribe to a meshcoretomqtt-style broker (topic ``meshcore/<IATA>/<PUBKEY>/packets``).

This is how observers already publish to LetsMesh-style brokers, so any
community broker (or your own Mosquitto fed by your own observers) can feed
the store directly, with no analyzer in between. Requires ``paho-mqtt``.
"""
from __future__ import annotations

import json
import sys
import time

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
    count = {"n": 0}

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
            if ingest_record(store, rec, f"mqtt:{host}", default_obs):
                count["n"] += 1
                if count["n"] % 200 == 0:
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
    start = time.time()
    client.loop_start()
    try:
        while duration_s is None or time.time() - start < duration_s:
            time.sleep(5)
            store.commit()
    except KeyboardInterrupt:
        pass
    finally:
        client.loop_stop()
        store.commit()
    return count["n"]
