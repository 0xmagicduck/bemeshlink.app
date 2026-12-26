"""Setup in the interface: the server, then the repeaters and the places to follow, one sub-entry each."""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from yarl import URL

from homeassistant.config_entries import (SOURCE_USER, ConfigEntry, ConfigEntryState, ConfigFlow, ConfigFlowResult,
                                          ConfigSubentryFlow, OptionsFlow, SubentryFlowResult)
from homeassistant.const import CONF_LATITUDE, CONF_LOCATION, CONF_LONGITUDE, CONF_NAME, CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (BooleanSelector, LocationSelector, LocationSelectorConfig, SelectOptionDict,
                                            SelectSelector, SelectSelectorConfig, SelectSelectorMode, TextSelector,
                                            TextSelectorConfig, TextSelectorType)
from homeassistant.util.location import distance

from .api import BemeshAmbiguous, BemeshClient, BemeshError, BemeshNotFound, BemeshRejected, BemeshUnexpected
from .const import CONF_AREAS, CONF_LIVE, CONF_OUTAGE_MAP, CONF_PUBLIC_KEY, DEFAULT_URL, DOMAIN, SUBENTRY_PLACE, SUBENTRY_REPEATER
from .entity import localized


def clean_url(text: str) -> str | None:
    """The address of the server without what follows it, None when it is not one."""
    try:
        url = URL(text.strip())
        if url.scheme not in ("http", "https") or not url.host or url.user or url.password:
            return None
        return str(url.with_query(None).with_fragment(None)).rstrip("/")
    except ValueError:
        return None


class BemeshConfigFlow(ConfigFlow, domain=DOMAIN):
    """One entry for each server."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._server("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._server("reconfigure", user_input)

    async def _server(self, step: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        current = self._get_reconfigure_entry() if step == "reconfigure" else None
        if user_input is not None:
            if (url := clean_url(user_input[CONF_URL])) is None:
                errors[CONF_URL] = "invalid_url"
            else:
                if current is None or current.data[CONF_URL] != url:
                    self._async_abort_entries_match({CONF_URL: url})
                try:
                    meta = await BemeshClient(async_get_clientsession(self.hass), url).data("meta")
                    region = meta["region"]
                    title = f"{region.get('brand') or 'BeMeshLink'} {localized(region, 'name', self.hass.config.language) or ''}".strip()
                except (BemeshNotFound, BemeshRejected, BemeshUnexpected, KeyError, TypeError, AttributeError):
                    errors["base"] = "not_bemeshlink"
                except BemeshError:
                    errors["base"] = "cannot_connect"
                else:
                    if current is not None and current.update_listeners:       # they reload it
                        return self.async_update_and_abort(current, data={CONF_URL: url})
                    if current is not None:
                        return self.async_update_reload_and_abort(current, data={CONF_URL: url})
                    return self.async_create_entry(title=title, data={CONF_URL: url})
        suggested = (user_input or {}).get(CONF_URL) or (current.data[CONF_URL] if current else DEFAULT_URL)
        return self.async_show_form(step_id=step, errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_URL, default=suggested): TextSelector(TextSelectorConfig(type=TextSelectorType.URL))}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return BemeshOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_REPEATER: RepeaterFlow, SUBENTRY_PLACE: PlaceFlow}


class BemeshOptionsFlow(OptionsFlow):
    """What to follow beside the network itself."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        areas = entry.runtime_data.coordinator.data.areas
        chosen = entry.options.get(CONF_AREAS, [])
        language = self.hass.config.language
        # an area chosen before stays offered though this analysis lacks it: the form would refuse it otherwise
        options = [SelectOptionDict(value=code, label=str(localized(areas.get(code) or {}, "name", language) or code))
                   for code in dict.fromkeys((*areas, *chosen))]
        fields: dict[Any, Any] = {}
        if options:
            fields[vol.Optional(CONF_AREAS, default=chosen)] = SelectSelector(
                SelectSelectorConfig(options=options, multiple=True, mode=SelectSelectorMode.DROPDOWN, sort=True))
        fields[vol.Required(CONF_OUTAGE_MAP, default=entry.options.get(CONF_OUTAGE_MAP, False))] = BooleanSelector()
        fields[vol.Required(CONF_LIVE, default=entry.options.get(CONF_LIVE, False))] = BooleanSelector()
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields))


class RepeaterFlow(ConfigSubentryFlow):
    """Choose a repeater, the nearest to home first."""

    _options: list[SelectOptionDict] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        entry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        client: BemeshClient = entry.runtime_data.client
        tracked = {s.unique_id for s in entry.subentries.values()}
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                node = await client.find_repeater(user_input[CONF_PUBLIC_KEY])
            except BemeshNotFound:
                errors[CONF_PUBLIC_KEY] = "unknown_repeater"
            except BemeshAmbiguous:
                errors[CONF_PUBLIC_KEY] = "ambiguous_repeater"
            except BemeshError:
                errors["base"] = "cannot_connect"
            else:
                if node["pk"] in tracked:
                    return self.async_abort(reason="already_configured")
                return self.async_create_entry(title=node.get("name") or node["pk"][:8], data={CONF_PUBLIC_KEY: node["pk"]},
                                               unique_id=node["pk"])
        if self._options is None:
            try:
                self._options = nearest_first(self.hass, await client.items("nodes", region=True), tracked)
            except BemeshError:
                return self.async_abort(reason="cannot_connect")
        return self.async_show_form(step_id="user", errors=errors, data_schema=vol.Schema({
            vol.Required(CONF_PUBLIC_KEY, default=(user_input or {}).get(CONF_PUBLIC_KEY, vol.UNDEFINED)): SelectSelector(
                SelectSelectorConfig(options=self._options, custom_value=True, mode=SelectSelectorMode.DROPDOWN))}))


def nearest_first(hass: HomeAssistant, nodes: list[dict[str, Any]], tracked: set[str | None]) -> list[SelectOptionDict]:
    """The distances are computed here: the position of the house is not sent."""
    rows = []
    for node in nodes:
        if node["pk"] in tracked:
            continue
        metres = None if node.get("lat") is None or node.get("lon") is None else \
            distance(hass.config.latitude, hass.config.longitude, node["lat"], node["lon"])
        label = f"{node.get('name') or '?'} ({node['pk'][:6]})" + ("" if metres is None else f" · {metres / 1000:.1f} km")
        rows.append((metres is None, metres or 0, label, node["pk"]))
    return [SelectOptionDict(value=pk, label=label) for _, _, label, pk in sorted(rows)]


class PlaceFlow(ConfigSubentryFlow):
    """Choose a place whose chances of reaching the mesh are followed."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._place("user", user_input)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._place("reconfigure", user_input)

    async def _place(self, step: str, user_input: dict[str, Any] | None) -> SubentryFlowResult:
        current = None if self.source == SOURCE_USER else self._get_reconfigure_subentry()
        if user_input is not None:
            # ten metres are enough for the model, and say no more than needed
            data = {key: round(user_input[CONF_LOCATION][key], 4) for key in (CONF_LATITUDE, CONF_LONGITUDE)}
            if current is None:
                return self.async_create_entry(title=user_input[CONF_NAME], data=data)
            return self.async_update_and_abort(self._get_entry(), current, title=user_input[CONF_NAME], data=data)
        home = {CONF_LATITUDE: self.hass.config.latitude, CONF_LONGITUDE: self.hass.config.longitude}
        return self.async_show_form(step_id=step, data_schema=vol.Schema({
            vol.Required(CONF_NAME, default=current.title if current else self.hass.config.location_name): str,
            vol.Required(CONF_LOCATION, default=dict(current.data) if current else home): LocationSelector(LocationSelectorConfig(radius=False))}))
