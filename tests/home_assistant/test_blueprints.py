"""The two automations offered for import, run against the entities of the integration."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
import shutil

import pytest

from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from conftest import MINE, at, load, poll

BLUEPRINTS = Path(__file__).parents[2] / "blueprints" / "automation" / "bemeshlink"


@pytest.fixture
async def automate(hass, tmp_path):
    """Set up one automation from a blueprint; the messages it sends come back in a list."""
    hass.config.config_dir = str(tmp_path)
    shutil.copytree(BLUEPRINTS, tmp_path / "blueprints" / "automation" / "bemeshlink")

    async def setup(path, message, **inputs):
        sent = []
        hass.services.async_register("test", "tell", lambda call: sent.append(call.data["message"]))
        assert await async_setup_component(hass, "automation", {"automation": {"use_blueprint": {
            "path": f"bemeshlink/{path}.yaml",
            "input": {**inputs, "actions": [{"action": "test.tell", "data": {"message": message}}]}}}})
        await hass.async_block_till_done()
        assert hass.states.async_all("automation")[0].state == "on"
        return sent

    return setup


ONLINE = ["binary_sensor.be_one_online", "binary_sensor.be_two_online"]


@pytest.fixture
def step(hass, server, entry, freezer):
    """Time goes by, then an analysis gives BE-ONE this state."""
    async def go(minutes, status, declared=None):
        for _ in range(minutes):
            freezer.tick(timedelta(minutes=1))
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done(wait_background_tasks=True)
        server.computed_at = dt_util.utcnow().timestamp()
        server.set(MINE, status, declared)
        await poll(hass, entry)
    return go


async def test_repeater_alert(hass, server, entry, automate, step):
    await load(hass, entry)
    sent = await automate("repeater_alert", "{{ name }} {{ down }}", repeaters=ONLINE)
    await step(0, "uncertain")
    await step(1, "likely-down", declared=False)
    assert sent == []
    await step(1, "likely-down")
    await step(1, "down")
    assert sent == ["BE-ONE True"]
    await step(1, "up")
    assert sent == ["BE-ONE True", "BE-ONE False"]


async def test_repeater_alert_across_reloads(hass, server, entry, automate, step):
    await load(hass, entry)
    sent = await automate("repeater_alert", "{{ name }} {{ down }}", repeaters=ONLINE)

    async def reload():
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await poll(hass, entry)

    await reload()
    assert sent == []
    server.set(MINE, "down")            # read first by the reload
    server.publish()
    await reload()
    assert sent == ["BE-ONE True"]
    await reload()                      # told once
    await step(30, "down")
    await reload()
    assert sent == ["BE-ONE True"]
    server.set(MINE, "up")
    server.publish()
    await reload()
    assert sent == ["BE-ONE True", "BE-ONE False"]


async def test_repeater_alert_after_a_wait(hass, server, entry, automate, step):
    await load(hass, entry)
    sent = await automate("repeater_alert", "{{ name }} {{ down }}", repeaters=ONLINE, patience={"hours": 2})
    await step(0, "down")
    await step(30, "up")
    assert sent == []                   # neither the short outage nor its end
    await step(10, "down")
    down_since = server.node(MINE)["outage_start"]
    await step(60, "down")
    server.node(MINE)["outage_start"] = down_since
    await hass.config_entries.async_reload(entry.entry_id)      # the wait starts again
    await hass.async_block_till_done()
    await step(119, "down")
    server.node(MINE)["outage_start"] = down_since
    assert sent == []
    await step(2, "down")
    assert sent == ["BE-ONE True"]
    server.node(MINE)["outage_start"] = down_since
    server.publish()
    await poll(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)      # told already
    await hass.async_block_till_done()
    await step(125, "up")
    assert sent == ["BE-ONE True", "BE-ONE False"]


async def test_tropo_alert(hass, server, entry, automate, freezer):
    await hass.config.async_set_time_zone("Europe/Brussels")
    times, tropo = server.data["tropo"]["times"], server.data["tropo"]
    freezer.move_to(at(times[0] + 60))
    tropo["belgium"] = [45, 60, 50]
    await load(hass, entry)
    sent = await automate("tropo_alert", "{{ index }} {{ when }}", peak="sensor.bemeshlink_belgium_tropo_peak_to_come")

    async def forecast(*belgium):
        tropo["belgium"] = list(belgium)
        server.publish()
        await poll(hass, entry)

    await forecast(45, 60, 150)
    told = ["150 " + at(times[2]).astimezone(dt_util.get_default_time_zone()).strftime("%d/%m %H:%M")]
    assert sent == told                 # the time of this peak, not of the one before
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await forecast(45, 60, 160)
    assert sent == told                 # still the same opening
    await forecast(45, 60, 50)
    await forecast(45, 130, 50)
    assert len(sent) == 2 and sent[1].startswith("130 ")
