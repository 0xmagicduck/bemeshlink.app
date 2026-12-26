"""What to join to a bug report: the options and the last analysis, without the followed places."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_LATITUDE, CONF_LONGITUDE, CONF_URL
from homeassistant.core import HomeAssistant

from .const import SUBENTRY_PLACE
from .coordinator import BemeshConfigEntry

PRIVATE = {CONF_LATITUDE, CONF_LONGITUDE, "title"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: BemeshConfigEntry) -> dict[str, Any]:
    runtime = entry.runtime_data
    data = asdict(runtime.coordinator.data)
    # what a place receives would give it away
    data["places"] = {key: value is not None for key, value in data["places"].items()}
    # long, and public anyway
    data["incidents"], data["failing"] = len(data["incidents"]), len(data["failing"])
    data["tropo"] = {key: value for key, value in (data["tropo"] or {}).items() if key not in ("values", "past")}
    data["score"] = {key: value for key, value in data["score"].items() if key != "history"}
    data["meta"] = {key: value for key, value in data["meta"].items() if key != "region"}
    data["areas"] = {code: {key: value for key, value in area.items() if key != "outline"} for code, area in data["areas"].items()}
    return {
        "url": entry.data[CONF_URL], "options": dict(entry.options),
        "subentries": [{"type": s.subentry_type, **(async_redact_data({"title": s.title, **s.data}, PRIVATE)
                                                    if s.subentry_type == SUBENTRY_PLACE else {"title": s.title, **s.data})}
                       for s in entry.subentries.values()],
        "live": runtime.stream.connected if runtime.stream else None,
        "last_update_success": runtime.coordinator.last_update_success,
        "snapshot": data,
    }
