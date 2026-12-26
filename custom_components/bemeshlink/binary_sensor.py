"""What is on or off: problems of the network and of the areas, repeaters online, tropo openings."""
from __future__ import annotations

from dataclasses import dataclass
from time import time
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity, BinarySensorEntityDescription
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity

from . import tropo
from .const import STALE_AFTER, signal_live
from .coordinator import BemeshConfigEntry, BemeshCoordinator, is_out
from .entity import AreaEntity, BemeshDescription, BemeshEntity, PlaceEntity, RepeaterEntity, add_all, is_online, moment
from .stream import LiveStream

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class BemeshBinaryDescription(BemeshDescription, BinarySensorEntityDescription):
    """A binary sensor and where its value is."""


def above(doc: dict[str, Any] | None, *where: float) -> bool | None:
    index = tropo.current(doc, time(), *where)
    return None if index is None else index >= tropo.threshold(doc)


def online_attrs(node: dict[str, Any], _language: str) -> dict[str, Any]:
    """Its position puts it on the map card; the time of the declaration tells an automation a new outage from an old one."""
    declared = moment(node.get("outage_start")) if is_out(node) else None
    return {**{k: node[f] for k, f in (("latitude", "lat"), ("longitude", "lon")) if node.get(f) is not None},
            "declared_at": declared.isoformat() if declared else None}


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
    BemeshBinaryDescription(key="online", translation_key="online", device_class=BinarySensorDeviceClass.CONNECTIVITY, value_fn=is_online,
                            attrs_fn=online_attrs),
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


class RepeaterBinary(RepeaterEntity, NetworkBinary, RestoreEntity):
    """A state of a tracked repeater. What changed during a restart, a long cut or a week of silence is written as a change
    from the last known state, on to off or off to on: an automation waiting for that change would miss it otherwise."""

    _last: bool | None = None       # known state, before what hid it
    _held = False                   # shown in place of the present one

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if before := await self.async_get_last_extra_data():
            self._last = before.as_dict().get("last")
        self._held = self._last is not None     # until the next poll: at startup, automations do not listen yet
        if not self._held:
            self._last = self._value

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        return RestoredExtraData({"last": self._last})

    @property
    def is_on(self) -> bool | None:
        return self._last if self._held else self._value

    @callback
    def _handle_coordinator_update(self) -> None:
        shown = self.hass.states.get(self.entity_id)
        if self.available and self._value is not None:
            if self._last not in (None, self._value) and shown and shown.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                self._held = True
                self.async_write_ha_state()
            self._last = self._value
        self._held = False
        super()._handle_coordinator_update()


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
