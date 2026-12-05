"""One device per room and one for RoomMind: names, area, renaming and removal."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.roommind import async_remove_config_entry_device
from custom_components.roommind.const import DOMAIN
from custom_components.roommind.entity import GLOBAL_DEVICE_ID, find_device

from .conftest import ROOM_AREA, room_config

pytestmark = pytest.mark.usefixtures("room_area", "room_states")


async def _ws(hass: HomeAssistant, hass_ws_client: WebSocketGenerator, msg: dict) -> dict:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(msg)
    response = await client.receive_json()
    assert response["success"], response
    await hass.async_block_till_done()
    return response


@pytest.fixture
async def room(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    room_area: object,
    room_states: None,
) -> None:
    """The living room, saved through the websocket API once its area and entities exist."""
    await _ws(hass, hass_ws_client, room_config())


def _room_device(hass: HomeAssistant) -> dr.DeviceEntry | None:
    return find_device(hass, ROOM_AREA)


@pytest.mark.usefixtures("room")
async def test_a_room_is_a_device_in_its_area(hass: HomeAssistant, device_registry: dr.DeviceRegistry) -> None:
    device = _room_device(hass)
    hub = find_device(hass, GLOBAL_DEVICE_ID)
    assert device is not None
    assert hub is not None
    assert device.name == "Wohnzimmer"
    assert device.area_id == ROOM_AREA
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert hub.name == "RoomMind"
    # The room climate is the device's main entity and carries its name
    assert hass.states.get(f"climate.{DOMAIN}_{ROOM_AREA}").name == "Wohnzimmer"
    assert hass.states.get(f"switch.{DOMAIN}_{ROOM_AREA}_cover_auto").name == "Wohnzimmer Automatic covers"


@pytest.mark.usefixtures("room")
async def test_a_display_name_renames_device_and_entities(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, device_registry: dr.DeviceRegistry
) -> None:
    await _ws(hass, hass_ws_client, {**room_config(), "display_name": "Lounge"})

    assert _room_device(hass).name == "Lounge"
    assert hass.states.get(f"climate.{DOMAIN}_{ROOM_AREA}").name == "Lounge"
    assert hass.states.get(f"switch.{DOMAIN}_{ROOM_AREA}_cover_auto").name == "Lounge Automatic covers"


@pytest.mark.usefixtures("room")
async def test_a_renamed_area_renames_a_room_without_display_name(
    hass: HomeAssistant, area_registry: ar.AreaRegistry, device_registry: dr.DeviceRegistry
) -> None:
    area_registry.async_update(ROOM_AREA, name="Wohnstube")
    await hass.async_block_till_done()

    assert _room_device(hass).name == "Wohnstube"


@pytest.mark.usefixtures("room")
async def test_a_name_given_by_the_user_wins(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, device_registry: dr.DeviceRegistry
) -> None:
    device_registry.async_update_device(_room_device(hass).id, name_by_user="Mein Wohnzimmer")
    await _ws(hass, hass_ws_client, {**room_config(), "display_name": "Lounge"})

    assert hass.states.get(f"climate.{DOMAIN}_{ROOM_AREA}").name == "Mein Wohnzimmer"


@pytest.mark.usefixtures("room")
async def test_deleting_the_room_removes_its_device(
    hass: HomeAssistant, hass_ws_client: WebSocketGenerator, device_registry: dr.DeviceRegistry
) -> None:
    await _ws(hass, hass_ws_client, {"type": "roommind/rooms/delete", "area_id": ROOM_AREA})

    assert _room_device(hass) is None
    assert find_device(hass, GLOBAL_DEVICE_ID) is not None


@pytest.mark.usefixtures("room")
async def test_only_a_device_without_its_room_can_be_removed_by_hand(
    hass: HomeAssistant, init_integration: MockConfigEntry, device_registry: dr.DeviceRegistry
) -> None:
    live = _room_device(hass)
    hub = find_device(hass, GLOBAL_DEVICE_ID)
    stale = device_registry.async_get_or_create(
        config_entry_id=init_integration.entry_id, identifiers={(DOMAIN, "abstellraum")}, name="Abstellraum"
    )

    assert await async_remove_config_entry_device(hass, init_integration, live) is False
    assert await async_remove_config_entry_device(hass, init_integration, hub) is False
    assert await async_remove_config_entry_device(hass, init_integration, stale) is True


async def test_setup_drops_the_device_of_a_room_deleted_while_home_assistant_was_down(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    frontend_stub: None,
    device_registry: dr.DeviceRegistry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=mock_config_entry.entry_id, identifiers={(DOMAIN, "abstellraum")}, name="Abstellraum"
    )

    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert find_device(hass, "abstellraum") is None
    assert find_device(hass, GLOBAL_DEVICE_ID) is not None
    await hass.config_entries.async_unload(mock_config_entry.entry_id)


async def test_an_upgraded_room_climate_gives_up_its_own_copy_of_the_area(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    room_area: object,
    room_states: None,
    entity_registry: er.EntityRegistry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Up to 2.4 the room climate carried the room's area itself; as the device's main entity it must not."""
    entity_registry.async_get_or_create(
        "climate",
        DOMAIN,
        f"{DOMAIN}_{ROOM_AREA}_climate",
        config_entry=init_integration,
        suggested_object_id=f"{DOMAIN}_{ROOM_AREA}",
    )
    entity_registry.async_update_entity(f"climate.{DOMAIN}_{ROOM_AREA}", area_id=ROOM_AREA)

    await _ws(hass, hass_ws_client, room_config())

    entry = entity_registry.async_get(f"climate.{DOMAIN}_{ROOM_AREA}")
    assert entry.area_id is None
    assert _room_device(hass).area_id == ROOM_AREA
    assert not [i for i in issue_registry.issues.values() if i.issue_id.startswith("entity_own_area_without_own_name")]


async def test_an_area_the_user_chose_for_the_room_climate_stays(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    room_area: object,
    room_states: None,
    area_registry: ar.AreaRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    other = area_registry.async_create("Flur")
    entity_registry.async_get_or_create(
        "climate",
        DOMAIN,
        f"{DOMAIN}_{ROOM_AREA}_climate",
        config_entry=init_integration,
        suggested_object_id=f"{DOMAIN}_{ROOM_AREA}",
    )
    entity_registry.async_update_entity(f"climate.{DOMAIN}_{ROOM_AREA}", area_id=other.id)

    await _ws(hass, hass_ws_client, room_config())

    assert entity_registry.async_get(f"climate.{DOMAIN}_{ROOM_AREA}").area_id == other.id
