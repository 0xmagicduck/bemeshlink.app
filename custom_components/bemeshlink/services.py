"""Actions that answer with data, for scripts, templates and voice assistants. All of them only read."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import voluptuous as vol

from homeassistant.const import ATTR_CONFIG_ENTRY_ID, CONF_LATITUDE, CONF_LOCATION, CONF_LONGITUDE
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.service import async_get_config_entry

from .api import API, BemeshAmbiguous, BemeshClient, BemeshError, BemeshNotFound, BemeshRejected
from .const import DEVICES, DOMAIN

PACKET_TYPES = ("REQ", "RESPONSE", "TXT_MSG", "ACK", "ADVERT", "GRP_TXT", "GRP_DATA", "ANON_REQ", "PATH", "TRACE",
                "MULTIPART", "CONTROL", "RAW_CUSTOM")
NODE_STATUSES = ("up", "uncertain", "likely-down", "down", "idle", "retired")
LIMIT = vol.All(vol.Coerce(int), vol.Range(min=1, max=200))
LOCATION = vol.Schema({vol.Required(CONF_LATITUDE): cv.latitude, vol.Required(CONF_LONGITUDE): cv.longitude}, extra=vol.REMOVE_EXTRA)


async def search_repeaters(client: BemeshClient, a: dict[str, Any]) -> Any:
    return await client.data("nodes", q=a.get("query"), status=a.get("status"), region=True, limit=a["limit"])


async def get_repeater(client: BemeshClient, a: dict[str, Any]) -> Any:
    return await client.data(f"nodes/{(await client.find_repeater(a['repeater']))['pk']}")


async def get_history(client: BemeshClient, a: dict[str, Any]) -> Any:
    return await client.data(f"history/{(await client.find_repeater(a['repeater']))['pk']}")


async def get_receptions(client: BemeshClient, a: dict[str, Any]) -> Any:
    answer = await client.get(f"{API}/heard", node=(await client.find_repeater(a["repeater"]))["pk"])
    return {"days": answer.get("days"), "items": (answer.get("data") or {}).get("items", [])[:a["limit"]]}


async def get_outages(client: BemeshClient, a: dict[str, Any]) -> Any:
    return await client.data("incidents", area=a.get("area"), open=a.get("open"), limit=a["limit"])


async def get_packets(client: BemeshClient, a: dict[str, Any]) -> Any:
    node = (await client.find_repeater(a["repeater"]))["pk"] if a.get("repeater") else None
    return await client.data("packets", node=node, type=a.get("type"), limit=a["limit"])


def position(a: dict[str, Any]) -> dict[str, float]:
    """Rounded to about ten metres, as for a followed place: enough for the model, and no more than needed."""
    return {"lat": round(a[CONF_LOCATION][CONF_LATITUDE], 4), "lon": round(a[CONF_LOCATION][CONF_LONGITUDE], 4)}


async def check_coverage(client: BemeshClient, a: dict[str, Any]) -> Any:
    return await client.data("reach", **position(a), device=a["device"])


async def suggest_prefix(client: BemeshClient, a: dict[str, Any]) -> Any:
    return await client.data("prefixes/suggest", **position(a), prefix=a.get("prefix"), limit=a["limit"])


REPEATER = {vol.Required("repeater"): cv.string}
SERVICES: dict[Callable[[BemeshClient, dict[str, Any]], Awaitable[Any]], dict[Any, Any]] = {
    search_repeaters: {vol.Optional("query"): cv.string, vol.Optional("status"): vol.In(NODE_STATUSES), vol.Optional("limit", default=25): LIMIT},
    get_repeater: REPEATER,
    get_history: REPEATER,
    get_receptions: {**REPEATER, vol.Optional("limit", default=25): LIMIT},
    get_outages: {vol.Optional("area"): cv.string, vol.Optional("open"): cv.boolean, vol.Optional("limit", default=25): LIMIT},
    get_packets: {vol.Optional("repeater"): cv.string, vol.Optional("type"): vol.In(PACKET_TYPES), vol.Optional("limit", default=25): LIMIT},
    check_coverage: {vol.Required(CONF_LOCATION): LOCATION, vol.Optional("device", default="street"): vol.In(DEVICES)},
    suggest_prefix: {vol.Required(CONF_LOCATION): LOCATION, vol.Optional("prefix"): cv.string,
                     vol.Optional("limit", default=8): vol.All(vol.Coerce(int), vol.Range(min=1, max=32))},
}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register every action of SERVICES under the name of its function."""
    def handler(work: Callable[[BemeshClient, dict[str, Any]], Awaitable[Any]]) -> Callable[[ServiceCall], Awaitable[Any]]:
        async def handle(call: ServiceCall) -> Any:
            entry = async_get_config_entry(hass, DOMAIN, call.data.get(ATTR_CONFIG_ENTRY_ID))
            try:
                return await work(entry.runtime_data.client, dict(call.data))
            except (BemeshNotFound, BemeshRejected) as exc:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="refused",
                                             translation_placeholders={"error": str(exc)}) from exc
            except BemeshAmbiguous as exc:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="ambiguous",
                                             translation_placeholders={"names": str(exc)}) from exc
            except BemeshError as exc:
                raise HomeAssistantError(translation_domain=DOMAIN, translation_key="update_failed",
                                         translation_placeholders={"error": str(exc)}) from exc
        return handle

    for work, fields in SERVICES.items():
        hass.services.async_register(DOMAIN, work.__name__, handler(work), supports_response=SupportsResponse.ONLY,
                                     schema=vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string, **fields}))
