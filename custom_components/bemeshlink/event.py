"""Events to start automations from: outages that begin and end, and the adverts of the tracked repeaters."""
from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import signal_advert
from .coordinator import BemeshConfigEntry, BemeshCoordinator
from .entity import BemeshEntity, RepeaterEntity, dig, localized, moment

PARALLEL_UPDATES = 0
STARTED, ENDED, HEARD = "outage_started", "outage_ended", "advert_heard"


async def async_setup_entry(hass: HomeAssistant, entry: BemeshConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities([OutageEvent(coordinator)])
    if entry.runtime_data.stream:
        for subentry in entry.subentries.values():
            if subentry.data.get("public_key"):
                async_add_entities([AdvertEvent(coordinator, subentry)], config_subentry_id=subentry.subentry_id)


class OutageEvent(BemeshEntity, EventEntity):
    """One event for each outage the server declares, and for each one it declares over."""

    _attr_event_types = [STARTED, ENDED]

    def __init__(self, coordinator: BemeshCoordinator) -> None:
        super().__init__(coordinator, EventEntityDescription(key="outage", translation_key="outage"))
        self._open = {i["pk"] for i in coordinator.data.outages}

    @callback
    def _handle_coordinator_update(self) -> None:
        data = self.coordinator.data
        now_open = {i["pk"] for i in data.outages}
        # a repeater that leaves the list without an end is one the server forgot, not one that came back
        for incident in sorted(data.incidents, key=lambda i: i.get("end") or 0, reverse=True):
            pk = incident["pk"]
            if incident.get("end") is None and pk not in self._open:
                self._tell(STARTED, incident)
            elif incident.get("end") is not None and pk in self._open and pk not in now_open:
                now_open.add(pk)        # its latest outage only: older ones may still be listed
                self._tell(ENDED, incident)
        self._open = {i["pk"] for i in data.outages}
        super()._handle_coordinator_update()

    def _tell(self, kind: str, incident: dict[str, Any]) -> None:
        area = self.coordinator.data.areas.get(incident.get("area")) or {}
        start, end = moment(incident.get("start")), moment(incident.get("end"))
        self._trigger_event(kind, {
            "name": incident.get("name"), "public_key": incident["pk"], "area": incident.get("area"),
            "area_name": localized(area, "name", self.coordinator.hass.config.language),
            "tracked": incident["pk"] in self.coordinator.tracked, "importance": incident.get("importance"),
            "cuts_off": dig(incident, "impact", "n_cut") or 0, "cause": dig(incident, "cause", "code"),
            "action": incident.get("action"), "started_at": start.isoformat() if start else None,
            "ended_at": end.isoformat() if end else None})
        self.async_write_ha_state()


class AdvertEvent(RepeaterEntity, EventEntity):
    """The repeater has just announced itself, and an observer heard it."""

    _attr_event_types = [HEARD]

    def __init__(self, coordinator: BemeshCoordinator, subentry: ConfigSubentry) -> None:
        super().__init__(coordinator, EventEntityDescription(key="advert_heard", translation_key="advert_heard"), subentry)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(
            self.hass, signal_advert(self.coordinator.config_entry.entry_id, self.public_key), self._heard))

    @callback
    def _heard(self, packet: dict[str, Any]) -> None:
        self._trigger_event(HEARD, {key: packet.get(key) for key in ("observer_name", "snr", "rssi", "hops")})
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        """An advert heard is news even of a repeater the last analysis had given up."""
        return True
