"""Tests of custom_components/bemeshlink in a real Home Assistant core, against a small server that answers as
meshinsight/api.py does (tests/test_home_assistant_contract.py compares their fields).

    (Python 3.14; the install command is in docs/home-assistant.md)
    pytest -c tests/home_assistant/pytest.ini --rootdir . tests/home_assistant
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import sys
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
import pytest

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

DOMAIN = "bemeshlink"
SAMPLE = json.loads((Path(__file__).parent / "sample.json").read_text(encoding="utf-8"))
MINE, OTHER = (n["pk"] for n in SAMPLE["nodes"][:2])


class Server:
    """The sections of ``sample.json``, editable by the test."""

    def __init__(self) -> None:
        self.data = copy.deepcopy(SAMPLE)
        self.computed_at = 1_798_307_612.8
        self.down = self.html = False
        self.refused: dict[str, int] = {}
        self.calls: list[str] = []
        self.streams: list[web.StreamResponse] = []
        self.cursors: list[str | None] = []
        self.url = ""
        self.closing = asyncio.Event()
        self.hold, self.held = asyncio.Event(), 0       # cleared, every answer but the live feed waits for it
        self.hold.set()

    def publish(self) -> None:
        """A new analysis."""
        self.computed_at += 1800

    def node(self, pk: str) -> dict:
        return next(n for n in self.data["nodes"] if n["pk"] == pk)

    def set(self, pk: str, status: str, declared: bool | None = None) -> None:
        """A state of a repeater, its outage declared with it unless told otherwise."""
        declared = status in ("likely-down", "down") if declared is None else declared
        self.node(pk).update(status=status, outage_start=self.computed_at if declared else None)

    async def handle(self, request: web.Request) -> web.StreamResponse:
        path = request.path.removeprefix("/mirror").removeprefix("/api/v1/")
        self.calls.append(path)
        if self.html:
            return web.Response(text="<html>Sign in</html>", content_type="text/html")
        if self.down:
            return web.Response(status=502, text="<html>Bad gateway</html>", content_type="text/html")
        if path in self.refused:
            return web.json_response({"error": "Refused"}, status=self.refused[path])
        if path == "live":
            return await self.live(request)
        if not self.hold.is_set():
            self.held += 1
            await self.hold.wait()
        value = self.answer(path, request.query)
        if value is None:
            return web.json_response({"error": "Unknown identifier"}, status=404)
        if path not in ("/tropo.json", "heard"):
            value = {"generated": self.computed_at - 50, "computed_at": self.computed_at, "data": value}
        body = json.dumps(value).encode()
        etag = f'"{hashlib.sha256(body).hexdigest()}"'
        if request.headers.get("If-None-Match") == etag:
            return web.Response(status=304, headers={"ETag": etag})
        return web.Response(body=body, content_type="application/json", headers={"ETag": etag})

    def answer(self, path: str, query) -> object:
        name, _, key = path.partition("/")
        if path == "/tropo.json":
            return self.data["tropo"]
        if name == "nodes" and key:
            return next(({**n, "clock": self.data["clock"].get(key)} for n in self.data["nodes"] if n["pk"] == key), None)
        if name in ("nodes", "incidents"):
            rows = self.data[name]
            if "status" in query:
                rows = [r for r in rows if r["status"] == query["status"]]
            if "region" in query:
                rows = [r for r in rows if r["region"]]
            if q := query.get("q", "").casefold():
                rows = [r for r in rows if q in r["name"].casefold() or r["pk"].startswith(q)]
            limit, offset = int(query.get("limit", 25)), int(query.get("offset", 0))
            end = offset + limit
            page = {"items": rows[offset:end], "total": len(rows), "next_offset": end if end < len(rows) else None}
            return {**page, "counts": self.data["incident_counts"]} if name == "incidents" else page
        if path == "heard":
            return {"node": query["node"], "days": 7, "data": {"items": [{"observer_name": "OBS", "snr": 4.0}] * 3}}
        if name == "history":
            return {"pk": key, "incidents": []}
        if path == "prefixes/suggest":
            return {"suggestions": [], "asked": dict(query)}
        if path == "packets":
            return {"items": [], "asked": dict(query)}
        return self.data.get(name)

    async def live(self, request: web.Request) -> web.StreamResponse:
        self.cursors.append(request.headers.get("Last-Event-ID"))
        answer = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await answer.prepare(request)
        self.streams.append(answer)
        await self.send("hello", {"reset": True, "packets": [self.advert(MINE, "past")]}, "s:1:0")
        try:
            await self.closing.wait()
        finally:
            self.streams.remove(answer)
        return answer

    @staticmethod
    def advert(pk: str, packet_hash: str, **more) -> dict:
        return {"hash": packet_hash, "type": "ADVERT", "origin": pk, "observer_name": "BE-OBS", "snr": 7.5, "rssi": -90.0, "hops": 2, "ts": 1000.0, **more}

    async def send(self, event: str, value: dict, cursor: str | None = None) -> None:
        head = f"id: {cursor}\n" if cursor else ""
        for stream in self.streams:
            await stream.write(f"{head}event: {event}\ndata: {json.dumps(value)}\n\n: ping\n\n".encode())


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations, socket_enabled):
    """The integration of this repository, and the local server."""


@pytest.fixture
async def server(aiohttp_server) -> AsyncGenerator[Server]:
    fake = Server()
    app = web.Application()
    app.router.add_get("/{path:.*}", fake.handle)
    fake.url = str((await aiohttp_server(app)).make_url("")).rstrip("/")
    yield fake
    fake.closing.set()
    fake.hold.set()


@pytest.fixture
def all_entities():
    """The entities disabled by default as well."""
    with patch("homeassistant.helpers.entity.Entity.entity_registry_enabled_default", True):
        yield


@pytest.fixture
def entry(server: Server) -> MockConfigEntry:
    """Two repeaters, a place, a province; the live feed is off, as by default."""
    return MockConfigEntry(domain=DOMAIN, title="BeMeshLink Belgium", data={"url": server.url}, options={"areas": ["be-vlg"]}, subentries_data=[
        ConfigSubentryData(subentry_type="repeater", title="BE-ONE", unique_id=MINE, data={"public_key": MINE}),
        ConfigSubentryData(subentry_type="repeater", title="BE-TWO", unique_id=OTHER, data={"public_key": OTHER}),
        ConfigSubentryData(subentry_type="place", title="Cabin", unique_id=None, data={"latitude": 50.5432, "longitude": 4.5678})])


async def load(hass: HomeAssistant, entry: MockConfigEntry, **options) -> None:
    entry.add_to_hass(hass)
    if options:
        hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """The next turn of the coordinator."""
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


def at(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, UTC)


async def until(check, seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not check():
            await asyncio.sleep(0.01)
