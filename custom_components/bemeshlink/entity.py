"""The four things an entity can describe: the network, an area, a repeater, a place."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import ATTRIBUTION, ATTRIBUTION_TROPO, CONF_AREAS, CONF_PUBLIC_KEY, DOMAIN, FAILING, SUBENTRY_PLACE, SUBENTRY_REPEATER
from .coordinator import BemeshConfigEntry, BemeshCoordinator, Snapshot, is_out

# ends of the unique ids of what only the live feed gives
LIVE_KEYS = ("_advert_heard", "_live_receptions", "_live_feed")
RELAY_PAGES = {"fr": "relais", "nl": "repeater"}


def dig(value: Any, *path: Any) -> Any:
    """value[a][b]..., None as soon as one is missing: a field an older server does not publish reads as unknown."""
    for key in path:
        try:
            value = value[key]
        except (KeyError, IndexError, TypeError):
            return None
    return value


def percent(value: float | None) -> float | None:
    return None if value is None else round(value * 100, 2)


def moment(value: float | None) -> datetime | None:
    return None if value is None else dt_util.utc_from_timestamp(value)


def localized(item: dict[str, Any], key: str, language: str) -> Any:
    """A text of the report, in French or Dutch when Home Assistant speaks it, in English otherwise."""
    return item.get(f"{key}_{language[:2]}") or item.get(key)


@dataclass(frozen=True, kw_only=True)
class BemeshDescription(EntityDescription):
    """``value_fn`` reads the entity's ``source``: a Snapshot for the network, a dict for the others."""

    value_fn: Callable[[Any], Any]
    attrs_fn: Callable[[Any, str], dict[str, Any]] | None = None
    tropo: bool = False
    leaf_only: bool = False     # the server gives it for the smallest areas only, not for those that hold others


def network_device(coordinator: BemeshCoordinator) -> dict[str, Any]:
    """The fields of the network's device, for DeviceInfo and for the registry (a DeviceInfo no longer unpacks since 2026.12)."""
    region = coordinator.data.meta.get("region") or {}
    language = coordinator.hass.config.language
    return {
        "identifiers": {(DOMAIN, coordinator.config_entry.entry_id)}, "entry_type": DeviceEntryType.SERVICE,
        "name": f"{region.get('brand') or 'BeMeshLink'} {localized(region, 'name', language) or ''}".strip(),
        "manufacturer": "BeMeshLink", "model": "MeshCore network", "sw_version": coordinator.data.meta.get("version"),
        "configuration_url": coordinator.client.url}


def area_device(entry_id: str, code: str) -> tuple[str, str]:
    return DOMAIN, f"{entry_id}_area_{code}"


class BemeshEntity(CoordinatorEntity[BemeshCoordinator]):
    """An entity of the network itself."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION
    entity_description: BemeshDescription

    def __init__(self, coordinator: BemeshCoordinator, description: EntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        if getattr(description, "tropo", False):
            self._attr_attribution = ATTRIBUTION_TROPO
        self._attr_unique_id = f"{self._base()}_{description.key}"
        self._attr_device_info = self._device()

    def _base(self) -> str:
        return self.coordinator.config_entry.entry_id

    def _device(self) -> DeviceInfo:
        return DeviceInfo(**network_device(self.coordinator))

    @property
    def source(self) -> Any:
        """What the description reads, None when the server no longer publishes it."""
        return self.coordinator.data

    @property
    def available(self) -> bool:
        return super().available and self.source is not None

    @property
    def _value(self) -> Any:
        source = self.source
        return None if source is None else self.entity_description.value_fn(source)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs = getattr(self.entity_description, "attrs_fn", None)
        source = self.source
        return attrs(source, self.coordinator.hass.config.language) if attrs and source is not None else None


class AreaEntity(BemeshEntity):
    """An entity of a Belgian region or province."""

    def __init__(self, coordinator: BemeshCoordinator, description: EntityDescription, code: str) -> None:
        self.code = code
        super().__init__(coordinator, description)

    def _base(self) -> str:
        return area_device(self.coordinator.config_entry.entry_id, self.code)[1]

    def _device(self) -> DeviceInfo:
        area = self.coordinator.data.areas.get(self.code) or {}
        return DeviceInfo(
            identifiers={area_device(self.coordinator.config_entry.entry_id, self.code)}, entry_type=DeviceEntryType.SERVICE,
            name=f"BeMeshLink {localized(area, 'name', self.coordinator.hass.config.language) or self.code}",
            manufacturer="BeMeshLink", model="MeshCore area", configuration_url=self.coordinator.client.url,
            via_device_id=self.coordinator.device_id)

    @property
    def source(self) -> dict[str, Any] | None:
        data: Snapshot = self.coordinator.data
        if (area := data.areas.get(self.code)) is None:
            return None
        inside = data.within(self.code)
        return {**area, "outages": [i for i in data.outages if i.get("area") in inside],
                "channel": dig(data.bottlenecks, "channel", "areas", self.code)}


class RepeaterEntity(BemeshEntity):
    """An entity of a tracked repeater."""

    def __init__(self, coordinator: BemeshCoordinator, description: EntityDescription, subentry: ConfigSubentry) -> None:
        self.public_key: str = subentry.data[CONF_PUBLIC_KEY]
        self.given_name = subentry.title
        super().__init__(coordinator, description)

    def _base(self) -> str:
        return f"{self.coordinator.config_entry.entry_id}_{self.public_key}"

    def _device(self) -> DeviceInfo:
        node = self.coordinator.data.repeaters.get(self.public_key) or {}
        page = RELAY_PAGES.get(self.coordinator.hass.config.language[:2], "relay")
        return DeviceInfo(
            identifiers={(DOMAIN, self._base())}, name=node.get("name") or self.given_name, manufacturer="MeshCore",
            model="Room server" if node.get("type") == "room" else "Repeater", serial_number=self.public_key,
            # only the repeaters of the region have a page of their own
            configuration_url=f"{self.coordinator.client.url}/{page}/{self.public_key}" if node.get("region") else self.coordinator.client.url,
            via_device_id=self.coordinator.device_id)

    @property
    def source(self) -> dict[str, Any] | None:
        data: Snapshot = self.coordinator.data
        node = data.repeaters.get(self.public_key)
        return None if node is None else {**node, "settings": data.settings.get(self.public_key)}


class PlaceEntity(BemeshEntity):
    """An entity of a place whose chances of reaching the mesh are followed."""

    def __init__(self, coordinator: BemeshCoordinator, description: EntityDescription, subentry: ConfigSubentry) -> None:
        self.subentry = subentry
        super().__init__(coordinator, description)

    def _base(self) -> str:
        return f"{self.coordinator.config_entry.entry_id}_{self.subentry.subentry_id}"

    def _device(self) -> DeviceInfo:
        return DeviceInfo(identifiers={(DOMAIN, self._base())}, name=self.subentry.title, manufacturer="BeMeshLink",
                          model="Place", entry_type=DeviceEntryType.SERVICE, configuration_url=self.coordinator.client.url,
                          via_device_id=self.coordinator.device_id)

    @property
    def source(self) -> dict[str, Any]:
        data: Snapshot = self.coordinator.data
        return {"reach": data.places.get(self.subentry.subentry_id), "tropo": data.tropo,
                "lat": self.subentry.data[CONF_LATITUDE], "lon": self.subentry.data[CONF_LONGITUDE]}


def add_all(entry: BemeshConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback, network: tuple, area: tuple,
            repeater: tuple, place: tuple | None = None) -> None:
    """Create the entities of a platform, from (class, descriptions) for each of the four kinds above."""
    coordinator = entry.runtime_data.coordinator
    (one, ones), (zone, zones) = network, area
    async_add_entities([*(one(coordinator, d) for d in ones),
                        *(zone(coordinator, d, code) for code in entry.options.get(CONF_AREAS, ()) for d in zones
                          if not d.leaf_only or coordinator.data.within(code) == {code})])
    kinds = {SUBENTRY_REPEATER: repeater, SUBENTRY_PLACE: place}
    for subentry in entry.subentries.values():
        if kind := kinds.get(subentry.subentry_type):
            async_add_entities([kind[0](coordinator, d, subentry) for d in kind[1]], config_subentry_id=subentry.subentry_id)


def is_online(node: dict[str, Any]) -> bool | None:
    """Quieter than usual is not down: the site waits for more before it says so, and so does this."""
    if (status := node.get("status")) in (None, "retired"):
        return None if status is None else False
    out = is_out(node)
    return None if out is None else not out


def state_of(node: dict[str, Any]) -> str:
    """One of STATUSES: the word of the site for this repeater, which is not always the raw status."""
    status, out = node.get("status") or "", is_out(node)
    if status == "retired":
        return status
    if out is None:
        return "silent"
    if out != (status in FAILING):      # an outage not confirmed yet, or one that lasts though its odds improve
        return "down" if out else "uncertain"
    return status.replace("-", "_")
