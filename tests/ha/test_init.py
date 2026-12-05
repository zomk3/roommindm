"""Setting RoomMind up, adding a room and unloading it, all through Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.roommind.const import DOMAIN

from .conftest import ROOM_AREA, room_config


async def test_setup_without_rooms_creates_the_global_switches(
    hass: HomeAssistant, init_integration: MockConfigEntry, entity_registry: er.EntityRegistry
) -> None:
    assert init_integration.state is ConfigEntryState.LOADED
    entity_ids = sorted(
        e.entity_id for e in er.async_entries_for_config_entry(entity_registry, init_integration.entry_id)
    )
    assert entity_ids == ["switch.roommind_climate_control", "switch.roommind_vacation"]


async def test_a_saved_room_gets_its_entities(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    room_area,  # noqa: ANN001
    room_states: None,
    hass_ws_client: WebSocketGenerator,
    entity_registry: er.EntityRegistry,
) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(room_config())
    response = await client.receive_json()
    assert response["success"], response
    await hass.async_block_till_done()

    entity_ids = {e.entity_id for e in er.async_entries_for_config_entry(entity_registry, init_integration.entry_id)}
    assert {
        f"climate.{DOMAIN}_{ROOM_AREA}",
        f"switch.{DOMAIN}_{ROOM_AREA}_climate_control",
        f"switch.{DOMAIN}_{ROOM_AREA}_cover_auto",
        f"binary_sensor.{DOMAIN}_{ROOM_AREA}_cover_paused",
        f"binary_sensor.{DOMAIN}_{ROOM_AREA}_air_quality",
        f"sensor.{DOMAIN}_{ROOM_AREA}_target_temp",
        f"sensor.{DOMAIN}_{ROOM_AREA}_mode",
    } <= entity_ids


async def test_unload_and_set_up_again(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert init_integration.state is ConfigEntryState.NOT_LOADED

    assert await hass.config_entries.async_setup(init_integration.entry_id)
    await hass.async_block_till_done()
    assert init_integration.state is ConfigEntryState.LOADED
