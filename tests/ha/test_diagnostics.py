"""Diagnostics as Home Assistant serves the download: JSON, a room's model, no occupancy timing."""

from __future__ import annotations

import json

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry
from pytest_homeassistant.typing import ClientSessionGenerator, WebSocketGenerator

from custom_components.roommind.const import VERSION

from .conftest import ROOM_AREA, room_config


@pytest.fixture
async def room(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    room_area: object,
    room_states: None,
) -> None:
    hass.states.async_set("binary_sensor.wohnzimmer_bewegung", "on", {"device_class": "motion"})
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({**room_config(), "occupancy_sensors": ["binary_sensor.wohnzimmer_bewegung"]})
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()


@pytest.mark.usefixtures("room")
async def test_diagnostics_download(
    hass: HomeAssistant, init_integration: MockConfigEntry, hass_client: ClientSessionGenerator
) -> None:
    diag = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)

    assert diag["schema_version"] == 2
    assert diag["integration"]["version"] == VERSION
    room = diag["rooms"][ROOM_AREA]
    assert room["model"]["n_updates"] >= 0
    assert set(room["model"]) >= {"alpha", "beta_h", "P_diagonal", "confidence", "model_params"}
    assert room["window"] == {"paused": False}
    assert room["device_states"][0]["entity_id"] == "climate.wohnzimmer_heizung"
    # Exports end up in public issues: an occupancy sensor's state is in, its timing is not
    assert "age_s" not in room["entities"]["binary_sensor.wohnzimmer_bewegung"]
    json.dumps(diag)  # the whole export is plain JSON
