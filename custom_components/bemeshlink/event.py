"""Events to start automations from: outages that begin and end, and the adverts of the tracked repeaters."""
from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.storage import Store

from .const import DOMAIN, signal_advert
from .coordinator import BemeshConfigEntry, BemeshCoordinator
from .entity import BemeshEntity, RepeaterEntity, dig, localized, moment

PARALLEL_UPDATES = 0
STARTED, ENDED, HEARD = "outage_started", "outage_ended", "advert_heard"
NEWS = 24 * 3600        # seconds: after a long stop, what is older is no longer told


async def async_setup_entry(hass: HomeAssistant, entry: BemeshConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    coordinator = entry.runtime_data.coordinator
    async_add_entities([OutageEvent(coordinator)])
    if entry.runtime_data.stream:
        for subentry in entry.subentries.values():
            if subentry.data.get("public_key"):
                async_add_entities([AdvertEvent(coordinator, subentry)], config_subentry_id=subentry.subentry_id)


def outage_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, float]]:
    """The outages already told, by public key, with the time each was declared."""
    return Store(hass, 1, f"{DOMAIN}.{entry_id}")


class OutageEvent(BemeshEntity, EventEntity):
    """One event for each outage the site declares, and for each one it declares over."""

    _attr_event_types = [STARTED, ENDED]

    def __init__(self, coordinator: BemeshCoordinator) -> None:
        super().__init__(coordinator, EventEntityDescription(key="outage", translation_key="outage"))
        self._store = outage_store(coordinator.hass, coordinator.config_entry.entry_id)
        self._open: dict[str, float] = {}

    async def async_added_to_hass(self) -> None:
        """What a restart hid is told at the next poll: at startup, automations do not listen yet."""
        await super().async_added_to_hass()
        if (told := await self._store.async_load()) is None:        # the very first time, those under way are not news
            await self._store.async_save(told := self._under_way())
        self._open = told

    def _under_way(self) -> dict[str, float]:
        return {i["pk"]: i["start"] for i in self.coordinator.data.outages}

    @callback
    def _handle_coordinator_update(self) -> None:
        super()._handle_coordinator_update()    # first: an event must not come out of "unavailable", which triggers ignore
        data, now_open = self.coordinator.data, self._under_way()
        news = data.computed_at - NEWS
        for incident in data.incidents:
            pk, start, end = incident["pk"], incident["start"], incident.get("end")
            if pk in now_open:
                if end is None and pk not in self._open and start > news:
                    self._tell(STARTED, incident)
            # an end after the start that was told: older outages of the same repeater may still be listed
            elif pk in self._open and end is not None and end > max(self._open[pk], news):
                self._tell(ENDED, incident)
        if now_open != self._open:
            self._open = now_open
            self.hass.async_create_task(self._store.async_save(now_open))

    def _tell(self, kind: str, incident: dict[str, Any]) -> None:
        area = self.coordinator.data.areas.get(incident.get("area")) or {}

        def at(when: float | None) -> str | None:
            return None if when is None else moment(when).isoformat()

        self._trigger_event(kind, {
            "name": incident.get("name"), "public_key": incident["pk"], "area": incident.get("area"),
            "area_name": localized(area, "name", self.coordinator.hass.config.language),
            "tracked": incident["pk"] in self.coordinator.tracked, "importance": incident.get("importance"),
            "cuts_off": dig(incident, "impact", "n_cut") or 0, "cause": dig(incident, "cause", "code"),
            "action": incident.get("action"), "started_at": at(incident.get("last") or incident["start"]),
            "declared_at": at(incident["start"]), "ended_at": at(incident.get("end"))})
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
