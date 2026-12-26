"""BeMeshLink in Home Assistant: the health of the Belgian MeshCore network, the repeaters you follow, the outages and
the tropo forecast, read from the public API of https://bemeshlink.app or of another server."""
from __future__ import annotations

from homeassistant.const import CONF_URL, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv, device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import BemeshClient
from .const import CONF_AREAS, CONF_LIVE, DOMAIN
from .coordinator import BemeshConfigEntry, BemeshCoordinator, RuntimeData
from .entity import LIVE_KEYS, area_device, network_device
from .event import outage_store
from .services import async_setup_services
from .stream import LiveStream

PLATFORMS = [Platform.BINARY_SENSOR, Platform.EVENT, Platform.GEO_LOCATION, Platform.SENSOR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the actions, there even while no server answers."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BemeshConfigEntry) -> bool:
    """Read the network once, then create its device and the entities."""
    entry.async_on_unload(entry.add_update_listener(_reload))       # first: what is added during the setup counts too
    client = BemeshClient(async_get_clientsession(hass), entry.data[CONF_URL])
    coordinator = BemeshCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = RuntimeData(client, coordinator, LiveStream(hass, entry, coordinator) if entry.options.get(CONF_LIVE) else None)
    coordinator.device_id = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, **network_device(coordinator)).id
    _remove_unselected(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if entry.runtime_data.stream:
        entry.runtime_data.stream.start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BemeshConfigEntry) -> bool:
    """Unload the entities; the repair issues come back with the next setup if they still hold."""
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        coordinator = entry.runtime_data.coordinator
        for pk in coordinator.tracked:
            ir.async_delete_issue(hass, DOMAIN, coordinator.issue_id(pk))
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: BemeshConfigEntry) -> None:
    await outage_store(hass, entry.entry_id).async_remove()


async def _reload(hass: HomeAssistant, entry: BemeshConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


def _remove_unselected(hass: HomeAssistant, entry: BemeshConfigEntry) -> None:
    """Forget the areas no longer chosen, and the live entities once the live feed is off."""
    devices, entities = dr.async_get(hass), er.async_get(hass)
    offered = {area_device(entry.entry_id, code) for code in entry.options.get(CONF_AREAS, ())}
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if any(i[0] == DOMAIN and i[1].startswith(f"{entry.entry_id}_area_") and i not in offered for i in device.identifiers):
            devices.async_remove_device(device.id)
    if not entry.options.get(CONF_LIVE):
        for entity in er.async_entries_for_config_entry(entities, entry.entry_id):
            if entity.unique_id.endswith(LIVE_KEYS):
                entities.async_remove(entity.entity_id)
