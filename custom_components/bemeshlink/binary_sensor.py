"""What is on or off: problems of the network and of the areas, repeaters online, tropo openings."""
from __future__ import annotations

from dataclasses import dataclass
from time import time
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import tropo
from .const import STALE_AFTER, signal_live
from .coordinator import BemeshConfigEntry, BemeshCoordinator
from .entity import AreaEntity, BemeshDescription, BemeshEntity, PlaceEntity, RepeaterEntity, add_all, is_online
from .stream import LiveStream

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class BemeshBinaryDescription(BemeshDescription, BinarySensorEntityDescription):
    """A binary sensor and where its value is."""


def above(doc: dict[str, Any] | None, *where: float) -> bool | None:
    index = tropo.current(doc, time(), *where)
    return None if index is None else index >= tropo.threshold(doc)


def health_drop(source: Any) -> bool:
    return bool(source.get("alert"))


NETWORK = (
    BemeshBinaryDescription(key="problem", translation_key="problem", device_class=BinarySensorDeviceClass.PROBLEM,
                            value_fn=lambda s: None if s.summary.get("level") is None else s.summary["level"] != "ok"),
    BemeshBinaryDescription(key="health_drop", translation_key="health_drop", device_class=BinarySensorDeviceClass.PROBLEM,
                            value_fn=lambda s: health_drop(s.score)),
    BemeshBinaryDescription(key="tropo_opening", translation_key="tropo_opening", tropo=True, value_fn=lambda s: above(s.tropo)),
    BemeshBinaryDescription(key="analysis_late", translation_key="analysis_late", device_class=BinarySensorDeviceClass.PROBLEM,
                            entity_category=EntityCategory.DIAGNOSTIC,
                            value_fn=lambda s: time() - s.computed_at > STALE_AFTER.total_seconds()),
)
AREA = (
    BemeshBinaryDescription(key="health_drop", translation_key="health_drop", device_class=BinarySensorDeviceClass.PROBLEM,
                            value_fn=health_drop),
)
REPEATER = (
    # its position puts it on the map card
    BemeshBinaryDescription(key="online", translation_key="online", device_class=BinarySensorDeviceClass.CONNECTIVITY, value_fn=is_online,
                            attrs_fn=lambda n, _: {k: n[f] for k, f in (("latitude", "lat"), ("longitude", "lon")) if n.get(f) is not None}),
    BemeshBinaryDescription(key="single_point_of_failure", translation_key="single_point_of_failure",
                            entity_category=EntityCategory.DIAGNOSTIC, value_fn=lambda n: n.get("articulation"),
                            attrs_fn=lambda n, _: {"cuts_off": len(n.get("cuts_off") or ())}),
)
PLACE = (
    BemeshBinaryDescription(key="tropo_opening", translation_key="tropo_opening", tropo=True,
                            value_fn=lambda p: above(p["tropo"], p["lat"], p["lon"])),
)


async def async_setup_entry(hass: HomeAssistant, entry: BemeshConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    add_all(entry, async_add_entities, (NetworkBinary, NETWORK), (AreaBinary, AREA), (RepeaterBinary, REPEATER), (PlaceBinary, PLACE))
    if stream := entry.runtime_data.stream:
        async_add_entities([LiveFeed(entry.runtime_data.coordinator, stream)])


class NetworkBinary(BemeshEntity, BinarySensorEntity):
    """A state of the network."""

    entity_description: BemeshBinaryDescription

    @property
    def is_on(self) -> bool | None:
        return self._value


class AreaBinary(AreaEntity, NetworkBinary):
    """A state of an area."""


class RepeaterBinary(RepeaterEntity, NetworkBinary):
    """A state of a tracked repeater."""


class PlaceBinary(PlaceEntity, NetworkBinary):
    """A state of a followed place."""


class LiveFeed(BemeshEntity, BinarySensorEntity):
    """Whether the live feed is connected."""

    def __init__(self, coordinator: BemeshCoordinator, stream: LiveStream) -> None:
        super().__init__(coordinator, BinarySensorEntityDescription(
            key="live_feed", translation_key="live_feed", device_class=BinarySensorDeviceClass.CONNECTIVITY,
            entity_category=EntityCategory.DIAGNOSTIC))
        self._stream = stream

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, signal_live(self.coordinator.config_entry.entry_id), self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        return True

    @property
    def is_on(self) -> bool:
        return self._stream.connected
