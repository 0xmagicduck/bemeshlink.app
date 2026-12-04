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
