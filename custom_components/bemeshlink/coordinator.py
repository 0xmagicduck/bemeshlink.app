"""One snapshot of the network for every entity, fetched again only when the server has published a new analysis."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from dataclasses import dataclass, field
import logging
from time import time
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import BemeshClient, BemeshError, BemeshNotFound, BemeshRejected
from .const import (CONF_OUTAGE_MAP, CONF_PUBLIC_KEY, DEVICES, DOMAIN, FAILING, GRACE, SCAN_INTERVAL, SUBENTRY_PLACE,
                    SUBENTRY_REPEATER)

_LOGGER = logging.getLogger(__name__)

PARALLEL = 4            # requests at once: the server is a small one, shared by the whole community


@dataclass
class Snapshot:
    """One published analysis, reduced to what the entities read."""

    computed_at: float
    summary: dict[str, Any]
    score: dict[str, Any]
    meta: dict[str, Any]
    uptime: dict[str, Any]
    areas: dict[str, dict[str, Any]]
    bottlenecks: dict[str, Any]
    incidents: list[dict[str, Any]]
    incident_counts: dict[str, Any]
    tropo: dict[str, Any] | None = None
    settings: dict[str, dict[str, Any]] = field(default_factory=dict)          # #BEmesh check, by public key
    repeaters: dict[str, dict[str, Any] | None] = field(default_factory=dict)  # by public key, None when unknown
    places: dict[str, dict[str, Any] | None] = field(default_factory=dict)     # by subentry, None when out of reach
    failing: list[dict[str, Any]] = field(default_factory=list)                # for the map, only when asked for

    @property
    def outages(self) -> list[dict[str, Any]]:
        """Those under way, the most important first."""
        return [i for i in self.incidents if i.get("end") is None]

    def within(self, code: str) -> set[str]:
        """An area and those it holds."""
        out = {code}
        while more := {c for c, a in self.areas.items() if a.get("parent") in out} - out:
            out |= more
        return out


@dataclass
class RuntimeData:
    """What a loaded config entry keeps."""

    client: BemeshClient
    coordinator: BemeshCoordinator
    stream: Any = None


BemeshConfigEntry = ConfigEntry[RuntimeData]


class BemeshCoordinator(DataUpdateCoordinator[Snapshot]):
    """Polls the smallest section; reads the others when the analysis is a new one."""

    config_entry: BemeshConfigEntry

    def __init__(self, hass: HomeAssistant, entry: BemeshConfigEntry, client: BemeshClient) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=SCAN_INTERVAL)
        self.client = client
        self.tracked: dict[str, str] = {}       # public key: name given when it was added
        self.sites: dict[str, tuple[float, float]] = {}
        for subentry_id, subentry in entry.subentries.items():
            if subentry.subentry_type == SUBENTRY_REPEATER:
                self.tracked[subentry.data[CONF_PUBLIC_KEY]] = subentry.title
            elif subentry.subentry_type == SUBENTRY_PLACE:
                self.sites[subentry_id] = subentry.data[CONF_LATITUDE], subentry.data[CONF_LONGITUDE]
        self.device_id = ""         # of the network, which the others hang from
        self._answered = 0.0
        self._incomplete = False
        self._slots = asyncio.Semaphore(PARALLEL)

    async def _async_update_data(self) -> Snapshot:
        try:
            head = await self.client.section("summary", cached=True)
            fresh = self.data is None or self._incomplete or head.get("computed_at") != self.data.computed_at
            data = await self._read(head) if fresh else self.data
        except BemeshError as exc:
            if self.data is not None and time() - self._answered < GRACE.total_seconds():
                _LOGGER.debug("Keeping the last analysis: %s", exc)
                return self.data
            raise UpdateFailed(translation_domain=DOMAIN, translation_key="update_failed",
                               translation_placeholders={"error": str(exc)}) from exc
        self._answered = time()
        if fresh:
            self._report_missing(data)
        return data

    async def _slot(self, work: Awaitable[Any]) -> Any:
        async with self._slots:
            return await work

    async def _optional(self, work: Awaitable[Any], default: Any = None) -> Any:
        """A part some servers do not publish, or a repeater they no longer know."""
        try:
            return await self._slot(work)
        except BemeshNotFound:
            return default

    async def _read(self, head: dict[str, Any]) -> Snapshot:
        get, entry = self.client.data, self.config_entry
        self._incomplete = False
        failing = [self._slot(self.client.items("nodes", region=True, status=s)) for s in FAILING] \
            if entry.options.get(CONF_OUTAGE_MAP) else []
        # gather, not TaskGroup: it raises the BemeshError itself, which the caller waits for
        work = [asyncio.ensure_future(w) for w in (
            self._slot(get("score")), self._slot(get("meta")), self._optional(get("uptime"), {}),
            self._optional(get("areas"), {}), self._optional(get("bottlenecks"), {}),
            self._optional(self.client.items("incidents"), []), self._optional(get("incidents", limit=1), {}),
            self._optional(self.client.get("/tropo.json", cached=True)),
            self._optional(get("bemesh"), {}) if self.tracked else asyncio.sleep(0, {}),
            asyncio.gather(*(self._optional(get(f"nodes/{pk}")) for pk in self.tracked)),
            asyncio.gather(*(self._place(key, *site) for key, site in self.sites.items())),
            asyncio.gather(*failing),
        )]
        try:
            score, meta, uptime, areas, bottlenecks, incidents, counts, tropo, bemesh, nodes, places, down = \
                await asyncio.gather(*work)
        except BaseException:
            for task in work:
                task.cancel()
            await asyncio.gather(*work, return_exceptions=True)
            raise
        return Snapshot(
            computed_at=head.get("computed_at") or 0.0, summary=head["data"], score=score, meta=meta, uptime=uptime,
            areas=areas, bottlenecks=bottlenecks, incidents=incidents, incident_counts=counts.get("counts") or {},
            # absent between a deployment and the next analysis: the last forecast holds
            tropo=tropo or (self.data.tropo if self.data else None),
            settings={pk: check for pk, check in (bemesh.get("nodes") or {}).items() if pk in self.tracked},
            repeaters=dict(zip(self.tracked, nodes)), places=dict(zip(self.sites, places)),
            failing=[n for page in down for n in page])

    async def _place(self, key: str, lat: float, lon: float) -> dict[str, Any] | None:
        """Chances of reaching the mesh from a place: rate limited, so a refusal must not cost the rest."""
        try:
            return await self._slot(self.client.data("reach", lat=lat, lon=lon, device=DEVICES[0]))
        except (BemeshNotFound, BemeshRejected):        # no coverage model, or a point outside of the region
            return None
        except BemeshError as exc:
            _LOGGER.debug("Coverage of a place not renewed: %s", exc)
            self._incomplete = True
            return self.data.places.get(key) if self.data else None

    def _report_missing(self, data: Snapshot) -> None:
        """A repair issue for each tracked repeater the server no longer publishes."""
        for pk, name in self.tracked.items():
            if data.repeaters.get(pk) is None:
                ir.async_create_issue(self.hass, DOMAIN, self.issue_id(pk), is_fixable=False,
                                      severity=ir.IssueSeverity.WARNING, translation_key="repeater_missing",
                                      translation_placeholders={"name": name, "public_key": pk[:8]})
            else:
                ir.async_delete_issue(self.hass, DOMAIN, self.issue_id(pk))

    def issue_id(self, pk: str) -> str:
        return f"repeater_missing_{self.config_entry.entry_id}_{pk}"
