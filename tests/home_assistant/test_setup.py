"""Setup, flows, coordinator, devices, repair issues and diagnostics."""
from __future__ import annotations

from datetime import timedelta
import json
from pathlib import Path

import pytest

from custom_components.bemeshlink.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.components.diagnostics import get_diagnostics_for_config_entry
from homeassistant.util import dt as dt_util

from conftest import MINE, OTHER, at, load, poll, until

FOLDER = Path(__file__).parents[2] / "custom_components" / DOMAIN


async def test_first_setup(hass, server):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert flow["type"] is FlowResultType.FORM

    async def give(url):
        return await hass.config_entries.flow.async_configure(flow["flow_id"], {"url": url})

    assert (await give("ftp://example.org"))["errors"] == {"url": "invalid_url"}
    server.down = True
    assert (await give(server.url))["errors"] == {"base": "cannot_connect"}
    server.down, server.html = False, True
    assert (await give(server.url))["errors"] == {"base": "not_bemeshlink"}
    server.html, meta = False, server.data.pop("meta")
    assert (await give(server.url))["errors"] == {"base": "not_bemeshlink"}
    server.data["meta"] = {k: v for k, v in meta.items() if k != "region"}
    assert (await give(server.url))["errors"] == {"base": "not_bemeshlink"}
    server.data["meta"] = meta
    done = await give(server.url + "/?lang=fr")
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert (done["title"], done["data"]) == ("BeMeshLink Belgium", {"url": server.url})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.bemeshlink_belgium_health_score").state == str(server.data["score"]["value"])

    again = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER}, data={"url": server.url})
    assert again["reason"] == "already_configured"


async def test_the_address_can_change(hass, server, entry, caplog):
    await load(hass, entry)
    server.calls.clear()
    flow = await entry.start_reconfigure_flow(hass)
    done = await hass.config_entries.flow.async_configure(flow["flow_id"], {"url": server.url + "/mirror/"})
    await hass.async_block_till_done()
    assert done["reason"] == "reconfigure_successful"
    assert entry.data["url"] == server.url + "/mirror" and entry.state is ConfigEntryState.LOADED
    assert server.calls.count("summary") == 1 and "update listener" not in caplog.text      # set up again once


async def test_add_a_repeater(hass, server, entry):
    hass.config.latitude, hass.config.longitude = 51.3, 4.5
    await load(hass, entry)
    flow = await hass.config_entries.subentries.async_init((entry.entry_id, "repeater"), context={"source": SOURCE_USER})
    options = flow["data_schema"].schema["public_key"].config["options"]
    # nearest first, no position last, neither those followed nor those of other countries
    assert [o["value"][:2] for o in options] == ["c3", "e5", "c4"]

    async def give(text):
        return await hass.config_entries.subentries.async_configure(flow["flow_id"], {"public_key": text})

    assert (await give("nobody"))["errors"] == {"public_key": "unknown_repeater"}
    assert (await give("be-three"))["errors"] == {"public_key": "ambiguous_repeater"}
    server.down = True
    assert (await give("c3c3c3c3"))["errors"] == {"base": "cannot_connect"}
    server.down = False
    done = await give("c3c3c3c3")
    assert (done["title"], done["data"]) == ("BE-THREE", {"public_key": "c3" * 32})
    await hass.async_block_till_done()
    assert hass.states.get("sensor.be_three_status").state == "down"

    flow = await hass.config_entries.subentries.async_init((entry.entry_id, "repeater"), context={"source": SOURCE_USER})
    assert (await give("BE-ONE"))["reason"] == "already_configured"


async def test_add_then_move_a_place(hass, server, entry):
    await load(hass, entry)
    start = await hass.config_entries.subentries.async_init((entry.entry_id, "place"), context={"source": SOURCE_USER})
    done = await hass.config_entries.subentries.async_configure(
        start["flow_id"], {"name": "Attic", "location": {"latitude": 50.123456789, "longitude": 4.987654321}})
    assert done["data"] == {"latitude": 50.1235, "longitude": 4.9877}
    await hass.async_block_till_done()
    assert hass.states.get("sensor.attic_reach_from_a_window").state == "80.4"
    place = next(s for s in entry.subentries.values() if s.title == "Attic")
    move = await entry.start_subentry_reconfigure_flow(hass, place.subentry_id)
    moved = await hass.config_entries.subentries.async_configure(
        move["flow_id"], {"name": "Roof", "location": {"latitude": 50.2, "longitude": 4.9}})
    assert moved["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries[place.subentry_id].title == "Roof"
    assert entry.runtime_data.coordinator.sites[place.subentry_id] == (50.2, 4.9)


async def test_a_place_added_during_the_setup_is_read(hass, server, entry):
    entry.add_to_hass(hass)
    server.hold.clear()
    setup = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
    await until(lambda: server.held)
    start = await hass.config_entries.subentries.async_init((entry.entry_id, "place"), context={"source": SOURCE_USER})
    await hass.config_entries.subentries.async_configure(start["flow_id"], {"name": "Attic", "location": {"latitude": 50.1, "longitude": 4.9}})
    server.hold.set()
    await setup
    await hass.async_block_till_done()
    assert hass.states.get("sensor.attic_reach_from_a_window").state == "80.4"


async def test_options_add_and_remove_devices(hass, server, entry):
    await load(hass, entry, live=True)
    entities = er.async_get(hass)

    def area(code):
        return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_area_{code}"), entry.entry_id)

    assert area("be-vlg")
    assert entities.async_get("event.be_one_advert_heard")
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    await hass.config_entries.options.async_configure(flow["flow_id"], {"areas": ["be-van"], "outage_map": True, "live": False})
    await hass.async_block_till_done()
    assert area("be-van")
    assert not area("be-vlg")
    assert not entities.async_get("event.be_one_advert_heard")
    assert entities.async_get("event.bemeshlink_belgium_outage")


async def test_removing_a_repeater_removes_its_device(hass, server, entry):
    await load(hass, entry)

    def device():
        return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, f"{entry.entry_id}_{MINE}"), entry.entry_id)

    assert device()
    hass.config_entries.async_remove_subentry(entry, next(k for k, s in entry.subentries.items() if s.unique_id == MINE))
    await hass.async_block_till_done()
    assert not device()
    assert hass.states.get("sensor.be_one_status") is None


async def test_unload(hass, server, entry):
    await load(hass, entry, live=True, outage_map=True)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_a_server_down_at_startup_is_tried_again(hass, server, entry):
    server.down = True
    await load(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_one_small_request_until_a_new_analysis(hass, server, entry):
    await load(hass, entry)
    server.calls.clear()
    await poll(hass, entry)
    assert server.calls == ["summary"]
    server.publish()
    server.data["score"]["value"] = 12.3
    await poll(hass, entry)
    assert "score" in server.calls
    assert hass.states.get("sensor.bemeshlink_belgium_health_score").state == "12.3"


async def test_a_deployment_hides_nothing_but_a_long_failure_does(hass, server, entry, freezer):
    await load(hass, entry)
    server.down = True
    await poll(hass, entry)
    assert hass.states.get("sensor.be_one_status").state == "up"
    freezer.tick(timedelta(minutes=16))
    await poll(hass, entry)
    assert hass.states.get("sensor.be_one_status").state == "unavailable"
    server.down = False
    await poll(hass, entry)
    assert hass.states.get("sensor.be_one_status").state == "up"


async def test_it_polls_by_itself(hass, server, entry, freezer):
    await load(hass, entry)
    server.calls.clear()
    freezer.tick(timedelta(minutes=2, seconds=5))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "summary" in server.calls


async def test_a_failure_halfway_is_tried_again(hass, server, entry):
    await load(hass, entry)
    server.publish()
    server.data["score"]["value"], server.refused["areas"] = 12.3, 500
    await poll(hass, entry)
    assert hass.states.get("sensor.bemeshlink_belgium_health_score").state != "12.3"
    server.refused.clear()
    await poll(hass, entry)
    assert hass.states.get("sensor.bemeshlink_belgium_health_score").state == "12.3"


async def test_a_place_refused_costs_only_the_place_and_is_asked_again(hass, server, entry):
    await load(hass, entry)
    server.publish()
    server.refused["reach"], server.data["score"]["value"] = 429, 12.3
    await poll(hass, entry)
    assert hass.states.get("sensor.bemeshlink_belgium_health_score").state == "12.3"
    assert hass.states.get("sensor.cabin_reach_from_the_roof").state == "100.0"     # the last answer
    server.refused = {"areas": 500}                     # the new attempt fails elsewhere: the place is still owed
    await poll(hass, entry)
    server.refused.clear()
    server.calls.clear()
    await poll(hass, entry)
    assert "reach" in server.calls
    server.calls.clear()
    await poll(hass, entry)
    assert server.calls == ["summary"]


@pytest.mark.parametrize("gone", ["uptime", "areas", "bottlenecks", "bemesh", "tropo", "reach"])
async def test_a_server_without_a_section(hass, server, entry, gone):
    server.data[gone] = None
    await load(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.be_one_status").state == "up"


async def test_the_last_forecast_holds_after_a_deployment(hass, server, entry, freezer):
    freezer.move_to(at(server.data["tropo"]["times"][0] + 60))
    await load(hass, entry)
    server.data["tropo"] = None
    server.publish()
    await poll(hass, entry)
    assert hass.states.get("sensor.bemeshlink_belgium_tropo_index").state == "45"


async def test_a_repeater_no_longer_published(hass, server, entry):
    await load(hass, entry)
    issues, issue = ir.async_get(hass), f"repeater_missing_{entry.entry_id}_{MINE}"
    assert not issues.async_get_issue(DOMAIN, issue)
    node = server.data["nodes"].pop(0)
    server.publish()
    await poll(hass, entry)
    assert issues.async_get_issue(DOMAIN, issue).translation_placeholders == {"name": "BE-ONE", "public_key": MINE[:8]}
    assert hass.states.get("binary_sensor.be_one_online").state == "unavailable"
    server.data["nodes"].append(node)
    server.publish()
    await poll(hass, entry)
    assert not issues.async_get_issue(DOMAIN, issue)
    assert hass.states.get("binary_sensor.be_one_online").state == "on"


async def test_diagnostics_hide_the_places(hass, hass_client, server, entry):
    await load(hass, entry)
    text = json.dumps(await get_diagnostics_for_config_entry(hass, hass_client, entry))
    assert OTHER in text
    for private in ("Cabin", "50.5432", "4.5678", '"best"'):
        assert private not in text


def test_every_text_in_three_languages():
    def paths(value, at=""):
        return {at} if isinstance(value, str) else {p for k, v in value.items() for p in paths(v, f"{at}/{k}")}

    texts = {lang: json.loads((FOLDER / "translations" / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "fr", "nl")}
    assert paths(texts["en"]) == paths(texts["fr"]) == paths(texts["nl"])
