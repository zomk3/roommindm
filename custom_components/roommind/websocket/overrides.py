"""Websocket commands for overrides: room temperature override and cover user override."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant

from ..const import (
    OVERRIDE_CUSTOM,
    OVERRIDE_ENDS,
    OVERRIDE_TYPES,
)
from ..store import get_store
from ..utils.schedule_utils import (
    mask_override_band,
    override_hold_until,
    override_preset_band,
    override_until_for_room,
    room_has_schedule,
)
from .common import _TARGET_TEMP, _get_coordinator, _send_error

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection


_LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Set override
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/override/set",
        vol.Required("area_id"): str,
        vol.Required("override_type"): vol.In(OVERRIDE_TYPES),
        vol.Optional("heat"): _TARGET_TEMP,
        vol.Optional("cool"): _TARGET_TEMP,
        # End: "room" = the room's override duration, "next_change" = the active schedule's next
        # change (without a schedule the room's override duration), "permanent" = until changed
        vol.Optional("end"): vol.In(OVERRIDE_ENDS),
        vol.Optional("duration"): vol.Coerce(float),  # hours (omit or 0 for permanent)
        # Legacy aliases of end "next_change"; `duration` is the fallback without a schedule
        vol.Optional("until_schedule_change", default=False): bool,
        vol.Optional("until_next_change"): bool,
    }
)
@websocket_api.async_response
async def websocket_override_set(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Set a temporary override for a room."""
    store = get_store(hass)
    area_id = msg["area_id"]
    override_type = msg["override_type"]
    duration_hours = msg.get("duration")

    room = store.get_room(area_id)
    if room is None:
        _send_error(connection, msg["id"], "not_found", "room_not_found", "Room '{area_id}' not found", area_id=area_id)
        return

    if override_type == OVERRIDE_CUSTOM:
        heat = msg.get("heat")
        cool = msg.get("cool")
        if heat is None and cool is None:
            _send_error(
                connection, msg["id"], "invalid", "override_needs_target", "Custom override requires heat and/or cool"
            )
            return
    else:
        heat, cool = override_preset_band(room, override_type)

    heat, cool = mask_override_band(heat, cool, room.get("climate_mode", "auto"))

    if heat is not None and cool is not None and cool < heat:
        _send_error(
            connection, msg["id"], "invalid", "override_cool_below_heat", "Cooling target must be >= heating target"
        )
        return

    now = time.time()
    end = msg.get("end")
    if end is None and (msg.get("until_schedule_change") or msg.get("until_next_change")):
        end = "next_change"
    if end == "permanent":
        override_until = None
    elif end == "next_change":
        if room_has_schedule(hass, room):
            override_until = override_hold_until(hass, room, now)
        elif duration_hours:
            override_until = now + duration_hours * 3600
        else:
            override_until = override_until_for_room(hass, room, now)
    elif end == "room" or (end is None and duration_hours is None):
        override_until = override_until_for_room(hass, room, now)
    else:
        override_until = (now + duration_hours * 3600) if duration_hours else None

    await store.async_update_room(
        area_id,
        {
            "override_heat": heat,
            "override_cool": cool,
            "override_until": override_until,
            "override_type": override_type,
        },
    )

    coordinator = _get_coordinator(hass)
    if coordinator:
        coordinator.clear_override_seed(area_id)
        await coordinator.async_request_refresh()

    connection.send_result(msg["id"], {"success": True, "override_until": override_until})


# ---------------------------------------------------------------------------
# Clear override
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/override/clear",
        vol.Required("area_id"): str,
    }
)
@websocket_api.async_response
async def websocket_override_clear(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Clear an active override for a room."""
    store = get_store(hass)
    area_id = msg["area_id"]

    room = store.get_room(area_id)
    if room is None:
        _send_error(connection, msg["id"], "not_found", "room_not_found", "Room '{area_id}' not found", area_id=area_id)
        return

    await store.async_update_room(
        area_id,
        {
            "override_heat": None,
            "override_cool": None,
            "override_until": None,
            "override_type": None,
        },
    )

    coordinator = _get_coordinator(hass)
    if coordinator:
        coordinator.clear_override_seed(area_id)
        await coordinator.async_request_refresh()

    connection.send_result(msg["id"], {"success": True})


# ---------------------------------------------------------------------------
# Clear cover user override
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/covers/clear_override",
        vol.Required("area_id"): str,
    }
)
@websocket_api.async_response
async def websocket_covers_clear_override(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Clear a user cover override so automatic cover control resumes."""
    store = get_store(hass)
    area_id = msg["area_id"]
    if store.get_room(area_id) is None:
        _send_error(connection, msg["id"], "not_found", "room_not_found", "Room '{area_id}' not found", area_id=area_id)
        return

    coordinator = _get_coordinator(hass)
    if coordinator:
        coordinator.clear_cover_override(area_id)
        await coordinator.async_request_refresh()

    connection.send_result(msg["id"], {"success": True})
