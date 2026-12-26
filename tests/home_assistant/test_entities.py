"""Values, events, map, live feed and actions."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.bemeshlink import binary_sensor, sensor, stream
from custom_components.bemeshlink.const import DOMAIN
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util.yaml import load_yaml_dict
from pytest_homeassistant_custom_component.common import async_capture_events

from conftest import MINE, OTHER, at, load, poll, until

FOLDER = Path(__file__).parents[2] / "custom_components" / DOMAIN


async def test_values(hass, server, entry, freezer, all_entities):
    freezer.move_to(at(server.data["tropo"]["times"][0] + 60))
    await load(hass, entry, areas=["be-vlg", "be-van"])
    summary, node = server.data["summary"], server.node(MINE)
    for entity, state in {
        "sensor.bemeshlink_belgium_status": summary["level"],
        "sensor.bemeshlink_belgium_repeaters_up": str(summary["repeaters_up"]),
        "sensor.bemeshlink_belgium_residents_covered": "12.7",
        "sensor.bemeshlink_belgium_channel_load": "8.86",
        "sensor.bemeshlink_belgium_pillar_coverage": "17.9",
        "sensor.bemeshlink_belgium_tropo_index": "45",
        "sensor.bemeshlink_belgium_tropo_peak_to_come": "120",
        "sensor.bemeshlink_belgium_unusual_long_links": "7",
        "binary_sensor.bemeshlink_belgium_problem": "on",
        "binary_sensor.bemeshlink_belgium_unusual_drop_in_health": "off",
        "binary_sensor.bemeshlink_belgium_tropo_opening": "off",
        # Flanders holds the outage of Antwerp, not that of Namur
        "sensor.bemeshlink_flanders_repeaters_down": "1",
        "sensor.bemeshlink_antwerp_repeaters_down": "1",
        "sensor.bemeshlink_flanders_channel_load": "11.0",
        "sensor.be_one_status": "up",
        "sensor.be_one_probability_of_being_up": "99.9",
        "sensor.be_one_airtime_over_24_h": "0.53",
        "sensor.be_one_median_snr": str(node["naive_snr"]),
        "sensor.be_one_availability_over_7_days": "100.0",
        "sensor.be_one_down_since": "unknown",
        "sensor.be_one_clock": "ok",
        "sensor.be_one_recommended_settings": "warn",
        "binary_sensor.be_one_online": "on",
        "binary_sensor.be_one_single_point_of_failure": "off",
        "binary_sensor.be_two_online": "on",        # uncertain is not down
        "sensor.be_two_recommended_settings": "unknown",
        "sensor.cabin_reach_from_the_street": "40.5",
        "sensor.cabin_best_repeater": "BE-ONE",
        "sensor.cabin_tropo_index": "40",
        "sensor.cabin_tropo_peak_to_come": "70",
    }.items():
        assert (entity, hass.states.get(entity).state) == (entity, state)
    assert hass.states.get("sensor.be_one_recommended_settings").attributes["to_review"] == ["zero_hop", "flood_max"]
    where = hass.states.get("binary_sensor.be_one_online").attributes
    assert (where["latitude"], where["longitude"]) == (51.2, 4.4)
    outages = hass.states.get("sensor.bemeshlink_belgium_repeaters_down").attributes["outages"]
    assert [(o["name"], o["cuts_off"]) for o in outages] == [("BE-THREE", 2), ("BE-THREE", 0)]


async def test_a_forecast_moves_with_the_clock(hass, server, entry, freezer):
    freezer.move_to(at(server.data["tropo"]["times"][0] + 60))
    await load(hass, entry)
    freezer.move_to(at(server.data["tropo"]["times"][1] + 60))
    await poll(hass, entry)
    assert hass.states.get("binary_sensor.bemeshlink_belgium_tropo_opening").state == "on"
    freezer.move_to(at(server.data["tropo"]["times"][2] + 4 * 3600))
    await poll(hass, entry)
    assert hass.states.get("sensor.bemeshlink_belgium_tropo_index").state == "unknown"


@pytest.mark.parametrize(("status", "online"), [("up", "on"), ("idle", "on"), ("uncertain", "on"), ("likely-down", "off"),
                                                ("down", "off"), ("retired", "off"), ("invented", "on")])
async def test_online(hass, server, entry, status, online):
    server.node(MINE)["status"] = status
    await load(hass, entry)
    assert hass.states.get("binary_sensor.be_one_online").state == online
    assert hass.states.get("sensor.be_one_status").state == ("unknown" if status == "invented" else status.replace("-", "_"))


async def test_fields_an_older_server_lacks(hass, server, entry, all_entities):
    """Nothing but the key: every figure is unknown, no entity fails."""
    server.data["nodes"][0] = {"pk": MINE, "name": "BE-ONE", "status": "up", "region": True}
    server.data.update(score={}, uptime={}, bottlenecks={}, reach={}, clock={}, bemesh={}, incident_counts={},
                       areas={"be-vlg": {"name": "Flanders"}}, meta={"region": {"name": "Belgium"}}, summary={"level": None})
    await load(hass, entry)
    known = {s.entity_id for s in hass.states.async_all(("sensor", "binary_sensor")) if s.state not in ("unknown", "unavailable")}
    assert "sensor.be_one_status" in known and "sensor.be_one_median_snr" not in known
    assert hass.states.get("sensor.be_one_median_snr").state == "unknown"


async def test_every_entity_has_a_name_and_every_state_a_translation(hass, server, entry, all_entities):
    await load(hass, entry, live=True)
    texts = json.loads((FOLDER / "translations" / "en.json").read_text(encoding="utf-8"))["entity"]
    used = set()
    for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        assert "name" in texts[item.domain][item.translation_key], item.entity_id
        used.add((item.domain, item.translation_key))
    assert used == {(domain, key) for domain, keys in texts.items() for key in keys}
    for description in (*sensor.NETWORK, *sensor.AREA, *sensor.REPEATER, *sensor.PLACE):
        if description.options:
            assert set(description.options) == set(texts["sensor"][description.key]["state"])
    icons = json.loads((FOLDER / "icons.json").read_text(encoding="utf-8"))["entity"]
    assert {(d, k) for d, keys in icons.items() for k in keys} - used == {("geo_location", "outage")}
    assert binary_sensor.NETWORK


async def test_outage_events(hass, server, entry):
    await load(hass, entry)
    entity = "event.bemeshlink_belgium_outage"
    assert hass.states.get(entity).state == "unknown"       # those under way at startup are not news
    changes = async_capture_events(hass, EVENT_STATE_CHANGED)

    def told():
        return [(e.data["new_state"].attributes["event_type"], e.data["new_state"].attributes["public_key"][:2])
                for e in changes if e.data["entity_id"] == entity]

    three, four, old = server.data["incidents"]
    three["end"] = three["start"] + 7200
    server.data["incidents"] = [
        {**old, "start": old["end"] + 9000, "end": None}, old, {**three, "start": 1, "end": 2}, three]      # c4: forgotten
    server.publish()
    await poll(hass, entry)
    assert sorted(told()) == [("outage_ended", "c3"), ("outage_started", "a1")]
    ended = next(e.data["new_state"].attributes for e in changes if e.data["entity_id"] == entity
                 and e.data["new_state"].attributes["event_type"] == "outage_ended")
    assert ended["ended_at"].startswith("2026-12-25") and ended["area_name"] == "Antwerp" and ended["cuts_off"] == 2
    await poll(hass, entry)
    assert len(told()) == 2


async def test_outage_map(hass, server, entry):
    hass.config.latitude, hass.config.longitude = 51.3, 4.5
    await load(hass, entry, outage_map=True)
    points = hass.states.async_all("geo_location")
    assert len(points) == 1         # the other one gives no position
    assert (points[0].state, points[0].attributes["source"], points[0].attributes["status"]) == ("0.0", DOMAIN, "down")
    server.node("c3" * 32)["status"] = "up"
    server.node(OTHER)["status"] = "down"
    server.publish()
    await poll(hass, entry)
    assert [p.attributes["friendly_name"] for p in hass.states.async_all("geo_location")] == ["BE-TWO"]


async def test_live_feed(hass, server, entry, monkeypatch, all_entities):
    monkeypatch.setattr(stream, "FIRST_WAIT", 0.05)
    await load(hass, entry, live=True)
    advert, feed = "event.be_one_advert_heard", "binary_sensor.bemeshlink_belgium_live_feed"
    await until(lambda: hass.states.get(feed).state == "on")
    assert hass.states.get(advert).state == "unknown"       # what the greeting brings is past
    changes = async_capture_events(hass, EVENT_STATE_CHANGED)
    await server.send("packets", {"packets": [
        server.advert(MINE, "h1"), server.advert(MINE, "h1", observer_name="LATER"), server.advert("ee" * 32, "h2"),
        server.advert(MINE, "h3", type="TXT_MSG")]}, "s:9:0")
    await until(lambda: hass.states.get(advert).state != "unknown")
    assert hass.states.get(advert).attributes["observer_name"] == "BE-OBS"
    assert len([e for e in changes if e.data["entity_id"] == advert]) == 1
    assert entry.runtime_data.stream.receptions_per_minute == 4

    server.publish()
    server.data["score"]["value"] = 12.3
    monkeypatch.setattr(stream, "SPREAD", 1)
    await server.send("report", {"generated": 1})
    await until(lambda: hass.states.get("sensor.bemeshlink_belgium_health_score").state == "12.3", 15)

    request = server.streams[0]
    request._req.transport.close()
    await until(lambda: len(server.cursors) == 2)
    assert server.cursors == [None, "s:9:0"]        # it resumes where it stopped
    await until(lambda: hass.states.get(feed).state == "on")


async def call(hass, name, **data):
    return await hass.services.async_call(DOMAIN, name, data, blocking=True, return_response=True)


async def test_actions(hass, server, entry):
    await load(hass, entry)
    assert [n["pk"][:2] for n in (await call(hass, "search_repeaters", query="be-three", status="down"))["items"]] == ["c3"]
    assert (await call(hass, "get_repeater", repeater="BE-ONE"))["clock"]["category"] == "ok"
    assert (await call(hass, "get_repeater", repeater="d5d5d5d5"))["name"] == "FR-FAR"
    assert (await call(hass, "get_history", repeater=MINE))["pk"] == MINE
    assert await call(hass, "get_receptions", repeater=MINE, limit=2) == {"days": 7, "items": [{"observer_name": "OBS", "snr": 4.0}] * 2}
    assert len((await call(hass, "get_outages", open=True))["items"]) == 3      # the filter is the server's
    assert (await call(hass, "get_packets", repeater="BE-ONE", type="ADVERT"))["asked"] == {"node": MINE, "type": "ADVERT", "limit": "25"}
    where = {"latitude": 50.5, "longitude": 4.5, "radius": 10}
    assert (await call(hass, "check_coverage", location=where, device="roof"))["by_device"]["roof"] == 1.0
    assert (await call(hass, "suggest_prefix", location=where, prefix="4e"))["asked"] == {"lat": "50.5", "lon": "4.5", "prefix": "4e", "limit": "8"}
    with pytest.raises(ServiceValidationError, match="Unknown repeater"):
        await call(hass, "get_repeater", repeater="nobody")
    with pytest.raises(ServiceValidationError, match="c4c4c4c4"):
        await call(hass, "get_history", repeater="BE-THREE")
    server.down = True
    with pytest.raises(HomeAssistantError, match="502"):
        await call(hass, "get_outages")


async def test_actions_without_a_server(hass, server, entry):
    await load(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ServiceValidationError):
        await call(hass, "get_outages")


async def test_every_action_is_described(hass, server, entry):
    await load(hass, entry)
    fields = load_yaml_dict(str(FOLDER / "services.yaml"))
    texts = json.loads((FOLDER / "translations" / "en.json").read_text(encoding="utf-8"))["services"]
    registered = hass.services.async_services_for_domain(DOMAIN)
    assert set(registered) == set(fields) == set(texts)
    for name, service in registered.items():
        assert {str(k) for k in service.schema.schema} == set(fields[name]["fields"]) == set(texts[name]["fields"]), name
