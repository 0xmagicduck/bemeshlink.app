"""Use your own MeshCore companion radio as an observer (raw RX log).

Relies on the ``meshcore`` Python package (pip install meshcore); its
RX_LOG_DATA events carry the raw packet bytes plus SNR/RSSI measured by
*your* radio. Experimental: field names are read tolerantly.
"""
from __future__ import annotations

import asyncio
import sys
import time

from ..store import Store
from .common import ingest_record


def run_companion(store: Store, port: str | None = None, host: str | None = None, baud: int = 115200,
                  ble: str | None = None, observer_id: str | None = None, lat: float | None = None,
                  lon: float | None = None, duration_s: float | None = None) -> int:
    try:
        from meshcore import EventType, MeshCore  # type: ignore
    except ImportError:
        raise SystemExit("meshcore is not installed: pip install meshcore")

    async def main() -> int:
        if host:
            mc = await MeshCore.create_tcp(host, 5000)
        elif ble:
            mc = await MeshCore.create_ble(ble)
        else:
            mc = await MeshCore.create_serial(port or "/dev/ttyUSB0", baud)
        me = (getattr(mc, "self_info", None) or {})
        obs = (observer_id or me.get("public_key") or "local-radio").lower()
        store.upsert_observer({"id": obs, "name": me.get("name") or "local radio",
                               "lat": lat if lat is not None else me.get("adv_lat"),
                               "lon": lon if lon is not None else me.get("adv_lon"),
                               "last_seen": time.time()}, "companion")
        n = {"v": 0}

        def on_rx(event):
            p = event.payload if isinstance(event.payload, dict) else {}
            raw = p.get("payload") or p.get("raw_hex") or p.get("data")
            if isinstance(raw, (bytes, bytearray)):
                raw = raw.hex()
            if ingest_record(store, {"raw": raw, "snr": p.get("snr"), "rssi": p.get("rssi"),
                                     "ts": time.time()}, "companion", obs):
                n["v"] += 1

        mc.subscribe(EventType.RX_LOG_DATA, on_rx)
        print(f"[companion] listening as {obs[:12]}…", file=sys.stderr)
        start = time.time()
        try:
            while duration_s is None or time.time() - start < duration_s:
                await asyncio.sleep(10)
                store.commit()
        finally:
            store.commit()
            await mc.disconnect()
        return n["v"]

    return asyncio.run(main())


# ------------------------------------------------------------------------- private observers pilot
async def _ask(command, timeout: float, error_type):
    """A local command's answer (no radio transmission), or None."""
    try:
        event = await asyncio.wait_for(command(), timeout)
    except Exception:            # hardware glue: a timeout, a closed port or a library error all mean no answer
        return None
    if event is None or getattr(event, "type", None) == error_type or not isinstance(getattr(event, "payload", None), dict):
        return None
    return event.payload


async def probe_radio(mc, error_type, timeout: float = 5.0) -> dict:
    """What the heartbeat needs to tell whether the radio is listening: the link, the radio profile, and the
    radio's own statistics (uptime, noise floor, receive counter); battery on firmware without them."""
    out = {"connected": bool(getattr(mc, "is_connected", False)), "self_info": dict(getattr(mc, "self_info", None) or {})}
    for kind, name in (("core", "get_stats_core"), ("radio", "get_stats_radio"), ("packets", "get_stats_packets")):
        command = getattr(mc.commands, name, None)
        if command is not None and (answer := await _ask(command, timeout, error_type)) is not None:
            out[kind] = answer
    if not any(k in out for k in ("core", "radio", "packets")):
        if (answer := await _ask(mc.commands.get_bat, timeout, error_type)) is not None:
            out["battery"] = answer
    return out


def run_companion_publisher(conf: dict, observer_id: str, port: str | None = None, host: str | None = None,
                            baud: int = 115200, ble: str | None = None, duration_s: float | None = None) -> dict:
    """The companion collector for the private observers pilot: the same radio events, published to the
    private broker (privobs.Publisher) instead of a local store, with a heartbeat every ``heartbeat_s``.
    Only local commands are sent to the radio; it transmits nothing. Exits after three heartbeats without
    a link, for the service manager to restart it."""
    try:
        from meshcore import EventType, MeshCore  # type: ignore
    except ImportError:
        raise SystemExit("meshcore is not installed: pip install meshcore")
    from .. import privobs

    holder = {}

    def publish(*args):
        holder["last"] = holder["client"].publish(*args)

    publisher = privobs.Publisher(observer_id, publish, prefix=conf["topic_prefix"],
                                  heartbeat_s=conf["heartbeat_s"], stall_s=conf["stall_s"], expected_radio=conf["radio"])
    client = holder["client"] = privobs.mqtt_client(conf, f"meshinsight-{observer_id}-{publisher.session}",
                                                    will=publisher.will())
    b = conf["broker"]
    client.connect_async(b["host"], int(b["port"]), keepalive=int(b.get("keepalive") or 60))
    client.loop_start()

    async def main():
        if host:
            mc = await MeshCore.create_tcp(host, 5000, auto_reconnect=True)
        elif ble:
            mc = await MeshCore.create_ble(ble, auto_reconnect=True)
        else:
            mc = await MeshCore.create_serial(port or "/dev/ttyUSB0", baud, auto_reconnect=True)
        publisher.set_radio(getattr(mc, "self_info", None))
        mc.subscribe(EventType.RX_LOG_DATA, lambda event: publisher.on_rx(event.payload))
        print(f"[companion] publishing as {observer_id} (session {publisher.session}) to {b['host']}", file=sys.stderr)
        start, lost = time.monotonic(), 0
        try:
            while duration_s is None or time.monotonic() - start < duration_s:
                beat = publisher.heartbeat(await probe_radio(mc, EventType.ERROR))
                lost = lost + 1 if "disconnected" in beat["reasons"] else 0
                if lost >= 3:
                    print("[companion] radio link lost", file=sys.stderr)
                    break
                await asyncio.sleep(publisher.heartbeat_s)
        finally:
            publisher.offline("radio_link_lost" if lost >= 3 else "stopped")
            await mc.disconnect()

    try:
        asyncio.run(main())
    finally:
        try:
            if "last" in holder:     # the offline status, sent last: let the queue drain for a while
                holder["last"].wait_for_publish(timeout=10)
        except (RuntimeError, ValueError):
            pass
        client.disconnect()
        client.loop_stop()
    return dict(publisher.counts, session=publisher.session)
