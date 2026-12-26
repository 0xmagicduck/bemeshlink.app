"""The repeaters that are down, on the map card (``geo_location_sources: [bemeshlink]``)."""
from __future__ import annotations

from typing import Any

from homeassistant.components.geo_location import GeolocationEvent
from homeassistant.const import UnitOfLength
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.location import distance

from .const import ATTRIBUTION, CONF_OUTAGE_MAP, DOMAIN
from .coordinator import BemeshConfigEntry
from .entity import moment, state_of

PARALLEL_UPDATES = 0


async def async_setup_entry(hass: HomeAssistant, entry: BemeshConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    if not entry.options.get(CONF_OUTAGE_MAP):
        return
    coordinator = entry.runtime_data.coordinator
    shown: dict[str, OutagePoint] = {}

    @callback
    def refresh() -> None:
        failing = {pk: n for pk, n in coordinator.data.out.items() if n.get("lat") is not None and n.get("lon") is not None}
        for pk in shown.keys() - failing.keys():
            hass.async_create_task(shown.pop(pk).async_remove(force_remove=True))
        fresh = []
        for pk, node in failing.items():
            if pk in shown:
                shown[pk].update_from(node)
            else:
                shown[pk] = OutagePoint(node)
                fresh.append(shown[pk])
        if fresh:
            async_add_entities(fresh)

    refresh()
    entry.async_on_unload(coordinator.async_add_listener(refresh))


class OutagePoint(GeolocationEvent):
    """One repeater that is down. No unique id: it leaves nothing in the registry once repaired."""

    _attr_should_poll = False
    _attr_source = DOMAIN
    _attr_attribution = ATTRIBUTION
    _attr_unit_of_measurement = UnitOfLength.KILOMETERS
    _attr_icon = "mdi:access-point-off"      # not in icons.json, which only serves entities of the registry

    def __init__(self, node: dict[str, Any]) -> None:
        self._read(node)

    def _read(self, node: dict[str, Any]) -> None:
        since = moment(node.get("silent_since") or node.get("outage_start"))
        self._attr_name = node.get("name") or node["pk"][:8]
        self._attr_latitude, self._attr_longitude = node["lat"], node["lon"]
        self._attr_extra_state_attributes = {"public_key": node["pk"], "status": state_of(node),
                                             "area": node.get("area"), "since": since.isoformat() if since else None}

    async def async_added_to_hass(self) -> None:
        self._measure()

    def _measure(self) -> None:
        home = self.hass.config
        metres = distance(home.latitude, home.longitude, self._attr_latitude, self._attr_longitude)
        self._attr_distance = None if metres is None else metres / 1000

    @callback
    def update_from(self, node: dict[str, Any]) -> None:
        self._read(node)
        if self.hass is not None:       # else still being added
            self._measure()
            self.async_write_ha_state()
