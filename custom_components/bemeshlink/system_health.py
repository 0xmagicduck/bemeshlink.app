"""Settings > System > Repairs > System information."""
from __future__ import annotations

from typing import Any

from homeassistant.components import system_health
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant, callback

from .const import DEFAULT_URL, DOMAIN
from .entity import moment


@callback
def async_register(hass: HomeAssistant, register: system_health.SystemHealthRegistration) -> None:
    register.async_register_info(system_health_info)


async def system_health_info(hass: HomeAssistant) -> dict[str, Any]:
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    url = entries[0].data[CONF_URL] if entries else DEFAULT_URL
    info: dict[str, Any] = {"can_reach_server": system_health.async_check_can_reach_url(hass, f"{url}/api/v1")}
    if entries:
        info["last_analysis"] = moment(entries[0].runtime_data.coordinator.data.computed_at)
    return info
