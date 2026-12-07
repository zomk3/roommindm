"""The roommind.set_override action, called the way an automation calls it."""

from __future__ import annotations

import pytest
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.typing import WebSocketGenerator

from custom_components.roommind.const import DOMAIN

from .conftest import ROOM_AREA, room_config

ROOM_CLIMATE = f"climate.{DOMAIN}_{ROOM_AREA}"

pytestmark = pytest.mark.usefixtures("room_area", "room_states")


@pytest.fixture
async def room(
    hass: HomeAssistant,
    init_integration: MockConfigEntry,
    hass_ws_client: WebSocketGenerator,
    room_area: object,
    room_states: None,
) -> None:
    """The living room, saved through the websocket API once its area and entities exist."""
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(room_config())
    assert (await client.receive_json())["success"]
    await hass.async_block_till_done()


@pytest.mark.usefixtures("room")
async def test_an_override_with_a_duration_shows_on_the_room_entity(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        DOMAIN,
        "set_override",
        {ATTR_ENTITY_ID: ROOM_CLIMATE, "preset": "comfort", "duration": {"hours": 2}},
        blocking=True,
    )
    await hass.async_block_till_done()

    state = hass.states.get(ROOM_CLIMATE)
    assert state is not None
    assert state.attributes["preset_mode"] == "comfort"
    assert state.attributes["override_until"] is not None


@pytest.mark.usefixtures("room")
async def test_two_ends_at_once_are_refused(hass: HomeAssistant) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(
            DOMAIN,
            "set_override",
            {ATTR_ENTITY_ID: ROOM_CLIMATE, "preset": "eco", "duration": {"hours": 1}, "until_next_change": True},
            blocking=True,
        )
    # Translated through strings.json (quality scale exception-translations)
    assert err.value.translation_key == "override_end_conflict"
    assert str(err.value) == "Set only one of duration, until and until next change"  # HA drops the final period


async def test_the_action_is_registered_once_and_outlives_an_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry
) -> None:
    """Registered in async_setup (quality scale action-setup), so automations validate while the entry is down."""
    assert hass.services.has_service(DOMAIN, "set_override")
    assert await hass.config_entries.async_unload(init_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.services.has_service(DOMAIN, "set_override")
