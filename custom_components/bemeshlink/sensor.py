"""Figures of the network, of the chosen areas, of the tracked repeaters and of the followed places."""
from __future__ import annotations

from dataclasses import dataclass
from time import time
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription, SensorStateClass
from homeassistant.const import PERCENTAGE, SIGNAL_STRENGTH_DECIBELS, EntityCategory, UnitOfLength, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import tropo
from .const import STATUSES
from .coordinator import BemeshConfigEntry, Snapshot, is_out
from .entity import (AreaEntity, BemeshDescription, BemeshEntity, PlaceEntity, RepeaterEntity, add_all, dig, localized,
                     moment, percent, state_of)
from .stream import LiveStream

PARALLEL_UPDATES = 0
LISTED = 20             # outages named in the attributes
PILLARS = ("liveness", "reliability", "resilience", "rf", "coverage", "congestion", "flow")
CLOCKS = ["ok", "drift", "wrong", "reset", "unset"]


@dataclass(frozen=True, kw_only=True)
class BemeshSensorDescription(BemeshDescription, SensorEntityDescription):
    """A sensor and where its value is."""


def figure(key: str, value_fn: Any, unit: str | None = None, digits: int = 0, **more: Any) -> BemeshSensorDescription:
    """A measured number, kept in the long-term statistics."""
    return BemeshSensorDescription(key=key, translation_key=key, value_fn=value_fn, native_unit_of_measurement=unit,
                                   suggested_display_precision=digits, state_class=SensorStateClass.MEASUREMENT, **more)


def date(key: str, value_fn: Any, **more: Any) -> BemeshSensorDescription:
    return BemeshSensorDescription(key=key, translation_key=key, value_fn=value_fn, device_class=SensorDeviceClass.TIMESTAMP, **more)


def choice(key: str, value_fn: Any, options: list[str], **more: Any) -> BemeshSensorDescription:
    """One of ``options``; a word this version does not know yet reads as unknown rather than fails."""
    def known(source: Any) -> str | None:
        value = value_fn(source)
        return value if value in options else None
    return BemeshSensorDescription(key=key, translation_key=key, value_fn=known, device_class=SensorDeviceClass.ENUM, options=options, **more)


def outage_list(outages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``since``: the last sign of life, as on the site. The outage is declared later, often by half a day."""
    return [{"name": i.get("name"), "area": i.get("area"),
             "since": last.isoformat() if (last := moment(i.get("last") or i.get("start"))) else None,
             "cuts_off": dig(i, "impact", "n_cut") or 0} for i in outages[:LISTED]]


def share_up(s: Snapshot) -> float | None:
    """Among the repeaters heard often enough to be judged, as on the site."""
    up, followed = s.summary.get("repeaters_followed_up"), s.summary.get("repeaters_followed")
    return s.summary.get("share_up") if up is None or not followed else up / followed


def measured(key: str) -> Any:
    """A figure the site withholds for a repeater heard too rarely: its gaps are missed receptions, not outages."""
    return lambda n: None if n.get("measurable") is False else n.get(key)


def pillar(name: str) -> BemeshSensorDescription:
    return figure(f"pillar_{name}", lambda s: next((p.get("value") for p in s.score.get("pillars") or () if p.get("key") == name), None),
                  digits=1, entity_registry_enabled_default=False)


def interval(source: dict[str, Any]) -> dict[str, Any]:
    ci = source.get("ci") or (None, None)
    return {"interval_low": ci[0], "interval_high": ci[1]}


def peak_attrs(doc: dict[str, Any] | None, *where: float) -> dict[str, Any]:
    """The time goes with the value: another entity still holds the time of the last peak when an automation reads it."""
    at = peak_time(doc, *where)
    return {"at": at.isoformat() if at else None}


def peak_time(doc: dict[str, Any] | None, *where: float) -> Any:
    best = tropo.peak(doc, time(), *where)
    return moment(best[0]) if best else None


def peak_value(doc: dict[str, Any] | None, *where: float) -> float | None:
    best = tropo.peak(doc, time(), *where)
    return best[1] if best else None


OFF = {"entity_registry_enabled_default": False}
DIAGNOSTIC = {"entity_category": EntityCategory.DIAGNOSTIC}

NETWORK = (
    choice("status", lambda s: s.summary.get("level"), ["ok", "warn", "bad"], attrs_fn=lambda s, language: {
        "sentence": localized(s.summary, "sentence", language), "reasons": s.summary.get("reasons"),
        "problems": [localized(p, "simple_title", language) for p in s.summary.get("problems") or ()]}),
    figure("health_score", lambda s: s.score.get("value"), digits=1, attrs_fn=lambda s, _: interval(s.score)),
    figure("health_now", lambda s: dig(s.score, "now", "value"), digits=1),
    figure("health_build", lambda s: dig(s.score, "build", "value"), digits=1, **OFF),
    *(pillar(name) for name in PILLARS),
    figure("repeaters_up", lambda s: s.summary.get("repeaters_up")),
    figure("repeaters_known", lambda s: s.summary.get("repeaters_in_service")),
    figure("repeaters_uncertain", lambda s: s.summary.get("repeaters_uncertain"), **OFF),
    figure("repeaters_down", lambda s: len(s.out), attrs_fn=lambda s, _: {"outages": outage_list(s.outages)}),
    figure("share_up", lambda s: percent(share_up(s)), PERCENTAGE, 1),
    figure("outages_started", lambda s: s.incident_counts.get("started_24h")),
    figure("outages_ended", lambda s: s.incident_counts.get("ended_24h")),
    figure("availability_7d", lambda s: percent(s.uptime.get("mean_up7")), PERCENTAGE, 1),
    figure("repair_time", lambda s: s.uptime.get("mttr_median_h"), UnitOfTime.HOURS, 1, device_class=SensorDeviceClass.DURATION, **OFF),
    figure("coverage_people", lambda s: percent(s.summary.get("coverage_people")), PERCENTAGE, 1),
    figure("coverage_land", lambda s: percent(s.summary.get("coverage_share")), PERCENTAGE, 1, **OFF),
    figure("relays_1h", lambda s: s.summary.get("relays_1h")),
    figure("traffic_level", lambda s: percent(s.summary.get("flow_ratio")), PERCENTAGE),
    figure("packets_24h", lambda s: dig(s.meta, "counts", "packets")),
    figure("channel_load", lambda s: percent(dig(s.bottlenecks, "channel", "median")), PERCENTAGE, 1),
    figure("observers", lambda s: dig(s.meta, "counts", "observers"), **DIAGNOSTIC),
    figure("tropo_index", lambda s: tropo.current(s.tropo, time()), tropo=True),
    figure("tropo_peak", lambda s: peak_value(s.tropo), tropo=True, attrs_fn=lambda s, _: peak_attrs(s.tropo)),
    date("tropo_peak_time", lambda s: peak_time(s.tropo), tropo=True),
    figure("tropo_far_links", lambda s: dig(s.tropo, "far"), tropo=True),
    date("last_analysis", lambda s: moment(s.computed_at), **DIAGNOSTIC),
    date("last_reception", lambda s: moment(s.meta.get("last_reception")), **DIAGNOSTIC),
)

AREA = (
    figure("health_score", lambda a: a.get("value"), digits=1, attrs_fn=lambda a, _: {**interval(a), "evidence": a.get("evidence")}),
    figure("health_now", lambda a: dig(a, "now", "value"), digits=1, **OFF),
    figure("repeaters_up", lambda a: a.get("up")),
    figure("repeaters_known", lambda a: a.get("in_service")),
    figure("repeaters_down", lambda a: len(a["outages"]), attrs_fn=lambda a, _: {"outages": outage_list(a["outages"])}),
    figure("channel_load", lambda a: percent(dig(a, "channel", "load")), PERCENTAGE, 1, leaf_only=True),
)

REPEATER = (
    choice("repeater_status", state_of, STATUSES),
    figure("alive_probability", lambda n: percent(n.get("p_alive")), PERCENTAGE),
    date("last_activity", lambda n: moment(n.get("silent_since"))),
    date("outage_since", lambda n: moment(n.get("silent_since") or n.get("outage_start")) if is_out(n) else None),
    figure("node_relays_1h", lambda n: n.get("relays_1h")),
    figure("node_relays_24h", lambda n: n.get("relays_24h")),
    figure("heard_by", lambda n: n.get("observers")),
    figure("duty_1h", lambda n: percent(n.get("duty_1h")), PERCENTAGE, 2, **OFF),
    figure("duty_24h", lambda n: percent(n.get("duty_24h")), PERCENTAGE, 2),
    figure("snr", lambda n: n.get("naive_snr"), SIGNAL_STRENGTH_DECIBELS, 1, device_class=SensorDeviceClass.SIGNAL_STRENGTH),
    figure("availability_7d", lambda n: percent(measured("up7")(n)), PERCENTAGE, 1),
    figure("availability_30d", lambda n: percent(measured("up30")(n)), PERCENTAGE, 1, **OFF),
    figure("outages_30d", measured("incidents30")),
    figure("importance", lambda n: percent(n.get("importance") or None), PERCENTAGE),       # 0: not computed abroad
    figure("neighbours", lambda n: n.get("degree")),
    figure("range", lambda n: n.get("range50_km"), UnitOfLength.KILOMETERS, 1, device_class=SensorDeviceClass.DISTANCE, **OFF),
    figure("advert_age", lambda n: n.get("last_advert_h"), UnitOfTime.HOURS, 1, device_class=SensorDeviceClass.DURATION, **OFF, **DIAGNOSTIC),
    choice("clock", lambda n: dig(n, "clock", "category"), CLOCKS, **DIAGNOSTIC),
    figure("clock_offset", lambda n: dig(n, "clock", "offset_s"), UnitOfTime.SECONDS, device_class=SensorDeviceClass.DURATION, **OFF, **DIAGNOSTIC),
    choice("settings", lambda n: dig(n, "settings", "state"), ["ok", "warn"], **DIAGNOSTIC, attrs_fn=lambda n, _: {
        "to_review": [name for name, check in (dig(n, "settings", "checks") or {}).items() if dig(check, 0) == "warn"]}),
)


def reach(device: str) -> BemeshSensorDescription:
    return figure(f"reach_{device}", lambda p: percent(dig(p, "reach", "by_device", device)), PERCENTAGE)


PLACE = (
    reach("street"), reach("window"), reach("roof"),
    BemeshSensorDescription(
        key="best_repeater", translation_key="best_repeater", value_fn=lambda p: dig(p, "reach", "best", 0, "name"),
        attrs_fn=lambda p, _: {"repeaters": [{"name": b.get("name"), "chance": percent(b.get("p")), "distance_km": b.get("km"),
                                             "direction": b.get("dir")} for b in dig(p, "reach", "best") or ()]}),
    figure("tropo_index", lambda p: tropo.current(p["tropo"], time(), p["lat"], p["lon"]), tropo=True),
    figure("tropo_peak", lambda p: peak_value(p["tropo"], p["lat"], p["lon"]), tropo=True,
           attrs_fn=lambda p, _: peak_attrs(p["tropo"], p["lat"], p["lon"])),
    date("tropo_peak_time", lambda p: peak_time(p["tropo"], p["lat"], p["lon"]), tropo=True),
)


async def async_setup_entry(hass: HomeAssistant, entry: BemeshConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    add_all(entry, async_add_entities, (NetworkSensor, NETWORK), (AreaSensor, AREA), (RepeaterSensor, REPEATER), (PlaceSensor, PLACE))
    if stream := entry.runtime_data.stream:
        async_add_entities([LiveReceptions(entry.runtime_data.coordinator, stream)], update_before_add=True)


class NetworkSensor(BemeshEntity, SensorEntity):
    """A figure of the network."""

    entity_description: BemeshSensorDescription
    _unrecorded_attributes = frozenset({"outages", "problems", "sentence", "repeaters"})

    @property
    def native_value(self) -> Any:
        return self._value


class AreaSensor(AreaEntity, NetworkSensor):
    """A figure of an area."""


class RepeaterSensor(RepeaterEntity, NetworkSensor):
    """A figure of a tracked repeater."""


class PlaceSensor(PlaceEntity, NetworkSensor):
    """A figure of a followed place."""


class LiveReceptions(BemeshEntity, SensorEntity):
    """Receptions of the last minute by every observer, read once a minute from the live feed."""

    _attr_should_poll = True

    def __init__(self, coordinator: Any, stream: LiveStream) -> None:
        super().__init__(coordinator, SensorEntityDescription(
            key="live_receptions", translation_key="live_receptions", state_class=SensorStateClass.MEASUREMENT,
            entity_registry_enabled_default=False))
        self._stream = stream

    @property
    def should_poll(self) -> bool:
        return True

    @property
    def available(self) -> bool:
        return self._stream.connected

    async def async_update(self) -> None:
        self._attr_native_value = self._stream.receptions_per_minute
