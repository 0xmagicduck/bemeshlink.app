"""The two automations offered for import, run against the entities of the integration."""
from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from homeassistant.setup import async_setup_component

from conftest import at, load, poll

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


async def test_repeater_alert(hass, server, entry, automate):
    await load(hass, entry)
    sent = await automate("repeater_alert", "{{ name }} {{ down }}", repeaters=["binary_sensor.be_one_online", "binary_sensor.be_two_online"])
    for status in ("uncertain", "likely-down", "down", "up"):
        server.data["nodes"][0]["status"] = status
        server.publish()
        await poll(hass, entry)
    assert sent == ["BE-ONE True", "BE-ONE False"]


async def test_tropo_alert(hass, server, entry, automate, freezer):
    await hass.config.async_set_time_zone("Europe/Brussels")
    start = server.data["tropo"]["times"][0]
    freezer.move_to(at(start + 60))
    peak, server.data["tropo"]["belgium"] = server.data["tropo"]["belgium"], [45, 50, 60]
    await load(hass, entry)
    sent = await automate("tropo_alert", "{{ index }} {{ when }}", peak="sensor.bemeshlink_belgium_tropo_peak_to_come",
                          peak_time="sensor.bemeshlink_belgium_tropo_peak_time")
    server.data["tropo"]["belgium"] = peak
    server.publish()
    await poll(hass, entry)
    assert len(sent) == 1 and sent[0].startswith("120 26/12 ")
