"""The live feed (Server-Sent Events, /api/v1/live): the adverts of the tracked repeaters as observers hear them, and
the notice of each new analysis. Optional: the server holds a limited number of streams for all its visitors."""
from __future__ import annotations

import asyncio
from collections import deque
import json
import logging
from random import uniform
from time import monotonic
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later

from .api import API
from .const import signal_advert, signal_live
from .coordinator import BemeshConfigEntry, BemeshCoordinator

_LOGGER = logging.getLogger(__name__)

SILENCE = 60            # seconds: the server sends at least a ping every 15
FIRST_WAIT, LAST_WAIT = 5, 300
SPREAD = 30             # seconds over which the listeners ask for a new analysis, not all at once
WINDOW = 60


class LiveStream:
    """Holds the connection for as long as the config entry is loaded."""

    def __init__(self, hass: HomeAssistant, entry: BemeshConfigEntry, coordinator: BemeshCoordinator) -> None:
        self.hass, self.entry, self.coordinator = hass, entry, coordinator
        self.connected = False
        self._heard: list[float] = []                   # receptions of the last minute received, by the time they carry
        self._heard_at = 0.0
        self._adverts: deque[str] = deque(maxlen=512)   # one advert is heard by many observers
        self._cursor: str | None = None
        self._cancel_refresh = None

    def start(self) -> None:
        self.entry.async_create_background_task(self.hass, self._run(), "bemeshlink live feed")
        self.entry.async_on_unload(self._stop_refresh)

    @property
    def receptions_per_minute(self) -> int:
        """The feed comes in batches, every five minutes or so, and replays what a lost connection missed: count by the time
        of the packets, not by that of their arrival."""
        return len(self._heard) if monotonic() - self._heard_at < 7 * WINDOW else 0

    async def _run(self) -> None:
        wait = FIRST_WAIT
        while True:
            retry_after = 0
            try:
                retry_after = await self._listen()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
                _LOGGER.debug("Live feed lost: %s", exc or type(exc).__name__)
            if self.connected:
                wait = FIRST_WAIT
                self._set_connected(False)
            await asyncio.sleep(max(retry_after, wait * uniform(0.8, 1.2)))
            wait = min(wait * 2, LAST_WAIT)

    async def _listen(self) -> int:
        """Read one connection to its end; the seconds the server asks to wait when it refuses."""
        headers = {"Accept": "text/event-stream"}
        if self._cursor:
            headers["Last-Event-ID"] = self._cursor
        async with self.coordinator.client.session.get(
                f"{self.coordinator.client.url}{API}/live", headers=headers, read_bufsize=2 ** 20,
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=SILENCE)) as answer:
            if answer.status != 200:
                _LOGGER.debug("Live feed refused: HTTP %s", answer.status)
                asked = answer.headers.get("Retry-After", "")
                return min(int(asked), 3600) if asked.isdecimal() else 0
            event, data, cursor = "", [], self._cursor
            async for raw in answer.content:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                if not line:
                    if data:
                        self._received(event, json.loads("\n".join(data)))
                    self._cursor = cursor       # only now: a message cut halfway is asked again
                    event, data = "", []
                elif line.startswith("id:"):
                    cursor = line[3:].strip()
                elif line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].removeprefix(" "))
        return 0

    @callback
    def _received(self, event: str, value: dict[str, Any]) -> None:
        if event == "hello":        # what it brings is past, already in the analysis
            self._set_connected(True)
        elif event == "packets":
            packets = value.get("packets") or ()
            times = [*self._heard, *(p["ts"] for p in packets if p.get("ts"))]
            self._heard = [t for t in times if t > max(times) - WINDOW]
            self._heard_at = monotonic()
            for packet in packets:
                self._advert(packet)
        elif event == "report" and self._cancel_refresh is None:
            self._cancel_refresh = async_call_later(self.hass, uniform(1, SPREAD), self._refresh)

    @callback
    def _advert(self, packet: dict[str, Any]) -> None:
        pk = packet.get("origin")
        if packet.get("type") != "ADVERT" or pk not in self.coordinator.tracked or packet.get("hash") in self._adverts:
            return
        self._adverts.append(packet.get("hash"))
        async_dispatcher_send(self.hass, signal_advert(self.entry.entry_id, pk), packet)

    @callback
    def _refresh(self, _now: Any) -> None:
        self._cancel_refresh = None
        # a task of the entry, cancelled with it
        self.entry.async_create_background_task(self.hass, self.coordinator.async_request_refresh(), "bemeshlink new analysis")

    @callback
    def _stop_refresh(self) -> None:
        if self._cancel_refresh is not None:
            self._cancel_refresh()
            self._cancel_refresh = None

    @callback
    def _set_connected(self, connected: bool) -> None:
        self.connected = connected
        async_dispatcher_send(self.hass, signal_live(self.entry.entry_id))
