"""Open window without a sensor: when the coordinator asks the detector and what follows from it."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.roommind.const import MODE_IDLE

from .conftest import _create_coordinator, _make_store_mock, make_mock_states_get
from .test_ghost_heating_guard import _room_for_guard

AREA = "living_room_abc12345"


def _coordinator(hass, entry, room_config=None, extra=None):
    room = {**_room_for_guard(setpoint_mode="proportional"), "window_detection_enabled": True, **(room_config or {})}
    store = _make_store_mock({AREA: room})
    store.get_settings.return_value = {"outdoor_temp_sensor": "sensor.outdoor_temp"}
    hass.data = {"roommind": {"store": store}}
    trv = ("heat", {"hvac_action": "heating", "current_temperature": 18.0, "temperature": 30})
    hass.states.get = MagicMock(
        side_effect=make_mock_states_get(
            temp="18.0", outdoor_temp="5.0", schedule_state="on", extra={"climate.living_room": trv, **(extra or {})}
        )
    )
    hass.services.async_call = AsyncMock()
    return _create_coordinator(hass, entry), room


def _assume_open(coordinator, until=9e12):
    coordinator.window_detector.observe = MagicMock(return_value=True)
    coordinator.window_detector.until = MagicMock(return_value=until)


@pytest.mark.asyncio
async def test_an_assumed_window_pauses_the_room_and_teaches_nothing(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry)
    _assume_open(coordinator)
    coordinator._ekf_training.process = MagicMock(wraps=coordinator._ekf_training.process)
    room = (await coordinator._async_update_data())["rooms"][AREA]
    assert room["window_open"] is True
    assert room["window_detected_until"] == 9e12
    assert room["mode"] == MODE_IDLE
    kwargs = coordinator._ekf_training.process.call_args.kwargs
    assert (kwargs["window_open"], kwargs["raw_open"]) == (False, True)


@pytest.mark.asyncio
async def test_the_detector_gets_the_readings_of_the_room(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry)
    coordinator.window_detector.observe = MagicMock(return_value=False)
    room = (await coordinator._async_update_data())["rooms"][AREA]
    call = coordinator.window_detector.observe.call_args
    assert (call.args[0], call.args[2], call.args[3]) == (AREA, 18.0, 5.0)
    assert call.kwargs == {"disturbed": False}
    assert (room["window_open"], room["window_detected_until"]) == (False, None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "config",
    [
        {"window_detection_enabled": False},
        {"temperature_sensor": ""},
        {"temperature_sensor": "climate.living_room"},
        {"window_sensors": ["binary_sensor.window"]},
    ],
)
async def test_not_asked_when_off_without_room_sensor_or_with_an_open_window(hass, mock_config_entry, config):
    coordinator, _ = _coordinator(hass, mock_config_entry, config, {"binary_sensor.window": ("on", {})})
    coordinator.window_detector.observe = MagicMock()
    coordinator.window_detector.remove_room = MagicMock()
    await coordinator._async_update_data()
    coordinator.window_detector.observe.assert_not_called()
    coordinator.window_detector.remove_room.assert_called_with(AREA)


def test_an_ac_disturbs_while_it_runs_and_an_hour_after(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry)
    room = {"devices": [{"entity_id": "climate.ac", "type": "ac"}]}

    def ran(state, now, **attrs):
        hass.states.get = MagicMock(return_value=state and MagicMock(state=state, attributes=attrs))
        return coordinator._ac_ran_recently(room, now)

    assert not ran("off", 10_000)
    assert not ran(None, 10_000)
    assert not ran("heat", 10_000, hvac_action="idle")
    assert not ran("fan_only", 10_000)
    assert ran("heat", 10_000)  # no action reported: it may run
    assert ran("off", 13_500)
    assert not ran("off", 13_600)
    assert ran("cool", 20_000, hvac_action="cooling")


def test_an_exhaust_fan_disturbs_for_an_hour_after_its_start(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry)
    started = MagicMock(state="on")
    started.last_changed.timestamp.return_value = 10_000
    hass.states.get = MagicMock(side_effect={"fan.bath": started}.get)
    room = {"ventilation_entity": "fan.bath"}
    assert coordinator._fan_started_recently(room, 13_599)
    assert not coordinator._fan_started_recently(room, 13_600)
    started.state = "off"
    assert not coordinator._fan_started_recently(room, 10_001)
    assert not coordinator._fan_started_recently({}, 10_001)


def test_a_removed_room_is_forgotten(hass, mock_config_entry):
    coordinator, _ = _coordinator(hass, mock_config_entry)
    registry = patch("homeassistant.helpers.entity_registry.async_get")
    with registry, patch.object(coordinator.window_detector, "remove_room") as remove:
        coordinator._forget_room(AREA)
    remove.assert_called_with(AREA)
