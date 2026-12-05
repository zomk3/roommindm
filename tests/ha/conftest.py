"""Fixtures for tests that load RoomMind through Home Assistant.

``tests/conftest.py`` replaces ``hass`` with a MagicMock for the unit tests. The tests in this
folder use Home Assistant's own ``hass`` fixture instead and set RoomMind up the way Home
Assistant does: config entry, platforms, websocket API, entity and area registries.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Generator
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from pytest_homeassistant import plugins as ha_plugins
from pytest_homeassistant.common import MockConfigEntry

from custom_components.roommind.const import DOMAIN

ROOM_AREA = "wohnzimmer"

# Home Assistant's own fixture, in place of the MagicMock from tests/conftest.py
hass = ha_plugins.hass


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Write .storage and the history CSVs into a temporary folder, not into the test package."""
    return hass_tmp_config_dir


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load custom_components/roommind."""


@pytest.fixture(autouse=True)
def _no_device_registry() -> None:
    """Keep the room device calls: this folder runs on a real device registry."""


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """The single RoomMind config entry, as the config flow creates it."""
    return MockConfigEntry(domain=DOMAIN, title="RoomMind", data={})


@pytest.fixture
def platforms() -> list[str] | None:
    """Platforms to load; None loads all. Override to snapshot one platform."""
    return None


@pytest.fixture
def room_states(hass: HomeAssistant) -> None:
    """Entities a living room brings: temperature sensor, thermostat, cover, CO2 sensor."""
    hass.states.async_set("sensor.wohnzimmer_temperatur", "20.5", {"unit_of_measurement": "°C"})
    hass.states.async_set(
        "climate.wohnzimmer_heizung",
        "heat",
        {
            "hvac_modes": ["off", "heat"],
            "temperature": 21.0,
            "current_temperature": 20.4,
            "min_temp": 5,
            "max_temp": 30,
        },
    )
    hass.states.async_set("cover.wohnzimmer_rollo", "open", {"current_position": 100})
    hass.states.async_set("sensor.wohnzimmer_co2", "650", {"unit_of_measurement": "ppm"})


@pytest.fixture
def room_area(area_registry: ar.AreaRegistry) -> ar.AreaEntry:
    """The Home Assistant area the RoomMind room belongs to."""
    return area_registry.async_create("Wohnzimmer")


def room_config() -> dict[str, Any]:
    """A room with one thermostat, a cover and a CO2 sensor, as the panel saves it."""
    return {
        "type": "roommind/rooms/save",
        "area_id": ROOM_AREA,
        "devices": [{"entity_id": "climate.wohnzimmer_heizung", "type": "trv"}],
        "temperature_sensor": "sensor.wohnzimmer_temperatur",
        "covers": ["cover.wohnzimmer_rollo"],
        "co2_sensor": "sensor.wohnzimmer_co2",
    }


@pytest.fixture
def frontend_stub(hass: HomeAssistant) -> Generator[None]:
    """The sidebar panel and card need the frontend package, which the test environment lacks.

    Home Assistant counts ``frontend`` as set up, and the two calls into it are replaced; the
    registration itself has its own tests in tests/test_panel_registration.py.
    """
    hass.config.components.add("frontend")
    with (
        patch("custom_components.roommind.async_register_built_in_panel"),
        patch("custom_components.roommind.async_remove_panel"),
        patch("custom_components.roommind.add_extra_js_url"),
        patch("custom_components.roommind.remove_extra_js_url"),
    ):
        yield


@pytest.fixture
async def init_integration(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    frontend_stub: None,
    platforms: list[str] | None,
) -> AsyncGenerator[MockConfigEntry]:
    """RoomMind set up through Home Assistant, without rooms."""
    mock_config_entry.add_to_hass(hass)
    if platforms is None:
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    else:
        with patch("custom_components.roommind.PLATFORMS", platforms):
            assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    yield mock_config_entry
    # Unload while the frontend stub is still in place
    if mock_config_entry.state.recoverable:
        await hass.config_entries.async_unload(mock_config_entry.entry_id)
        await hass.async_block_till_done()
