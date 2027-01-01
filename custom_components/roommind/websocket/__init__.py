"""WebSocket API of RoomMind: one module per area, registered here."""

from __future__ import annotations

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from .model import (
    websocket_boost_learning,
    websocket_get_analytics,
    websocket_get_diagnostics,
    websocket_thermal_reset,
    websocket_thermal_reset_all,
)
from .overrides import (
    websocket_covers_clear_override,
    websocket_heat_source_override_clear,
    websocket_heat_source_override_set,
    websocket_override_clear,
    websocket_override_set,
)
from .rooms import (
    websocket_delete_room,
    websocket_device_rooms,
    websocket_list_rooms,
    websocket_save_room,
    websocket_update_device,
)
from .schedules import (
    websocket_delete_schedule,
    websocket_import_schedule,
    websocket_list_schedules,
    websocket_save_schedule,
)
from .settings import websocket_get_settings, websocket_save_settings


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register all RoomMind WebSocket commands."""
    websocket_api.async_register_command(hass, websocket_import_schedule)
    websocket_api.async_register_command(hass, websocket_list_schedules)
    websocket_api.async_register_command(hass, websocket_save_schedule)
    websocket_api.async_register_command(hass, websocket_delete_schedule)
    websocket_api.async_register_command(hass, websocket_list_rooms)
    websocket_api.async_register_command(hass, websocket_save_room)
    websocket_api.async_register_command(hass, websocket_device_rooms)
    websocket_api.async_register_command(hass, websocket_update_device)
    websocket_api.async_register_command(hass, websocket_delete_room)
    websocket_api.async_register_command(hass, websocket_override_set)
    websocket_api.async_register_command(hass, websocket_override_clear)
    websocket_api.async_register_command(hass, websocket_heat_source_override_set)
    websocket_api.async_register_command(hass, websocket_heat_source_override_clear)
    websocket_api.async_register_command(hass, websocket_get_settings)
    websocket_api.async_register_command(hass, websocket_save_settings)
    websocket_api.async_register_command(hass, websocket_get_analytics)
    websocket_api.async_register_command(hass, websocket_thermal_reset)
    websocket_api.async_register_command(hass, websocket_thermal_reset_all)
    websocket_api.async_register_command(hass, websocket_boost_learning)
    websocket_api.async_register_command(hass, websocket_get_diagnostics)
    websocket_api.async_register_command(hass, websocket_covers_clear_override)
