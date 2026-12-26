"""Heating without effect: what the coordinator feeds the detector and what it shows and stores."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.roommind.const import MODE_HEATING

from .conftest import _create_coordinator, _make_store_mock, make_mock_states_get
from .test_ghost_heating_guard import _room_for_guard

STATE = {
    "since": 1_000.0,
    "confirmed": 9e12,
    "source": "radiator",
    "model": {"C": 1.0, "U": 0.06, "Q_heat": 2.2},
}


def _coordinator(hass, entry, settings: dict | None = None, **states):
    room = _room_for_guard(setpoint_mode="proportional")
    store = _make_store_mock({room["area_id"]: room})
    store.get_settings.return_value = {"outdoor_temp_sensor": "sensor.outdoor_temp", **(settings or {})}
    hass.data = {"roommind": {"store": store}}
    device = ("heat", {"hvac_action": "heating", "current_temperature": 19.5, "temperature": 30})
    hass.states.get = MagicMock(
        side_effect=make_mock_states_get(
            **{"temp": "19.5", "outdoor_temp": "5.0", "schedule_state": "on", **states},
            extra={"climate.living_room": device},
        )
    )
    hass.services.async_call = AsyncMock()
    return _create_coordinator(hass, entry), store


@pytest.mark.asyncio
async def test_the_detector_gets_the_delivered_heat_and_the_target(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry)
    coordinator._heating_faults.observe = MagicMock()
    await coordinator._async_update_data()
    kwargs = coordinator._heating_faults.observe.call_args.kwargs
    assert kwargs["mode"] == MODE_HEATING
    assert kwargs["power"] == 1.0
    assert (kwargs["temp"], kwargs["target"], kwargs["outdoor"]) == (19.5, 21.0, 5.0)
    assert (kwargs["source"], kwargs["slow"]) == ("radiator", False)


@pytest.mark.asyncio
async def test_without_an_outdoor_temperature_nothing_is_judged(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry, outdoor_temp=None)
    coordinator._heating_faults.observe = MagicMock()
    coordinator._heating_faults.interrupt = MagicMock()
    await coordinator._async_update_data()
    coordinator._heating_faults.observe.assert_not_called()
    coordinator._heating_faults.interrupt.assert_called_once_with("living_room_abc12345")


@pytest.mark.asyncio
async def test_a_stored_fault_is_shown_and_a_model_reset_drops_it(hass, mock_config_entry):
    area_id = "living_room_abc12345"
    coordinator, store = _coordinator(hass, mock_config_entry, {"heating_fault_state": {area_id: STATE}})
    data = await coordinator._async_update_data()
    assert data["rooms"][area_id]["heating_fault_since"] == 1_000.0

    coordinator.reset_thermal_room(area_id)
    data = await coordinator._async_update_data()
    assert data["rooms"][area_id]["heating_fault_since"] is None
    assert any(c.args[0] == {"heating_fault_state": {}} for c in store.async_save_settings.await_args_list)
