"""Websocket commands for reusable schedules."""

from __future__ import annotations

import logging
import uuid
from functools import partial
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from ..errors import RoomMindValidationError
from ..store import get_store
from ..utils.reusable_schedule import import_helper_blocks, validate_schedule
from .common import _get_coordinator, _send_error, _send_validation_error

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection


_LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


@callback
@websocket_api.websocket_command({vol.Required("type"): "roommind/schedules/list"})
@websocket_api.async_response
async def websocket_list_schedules(hass: HomeAssistant, connection: ActiveConnection, msg: dict) -> None:
    """List reusable schedules and their linked room assignments."""
    store = get_store(hass)
    schedules = store.get_schedules()
    rooms = store.get_rooms()
    for schedule_id, schedule in schedules.items():
        schedule["area_ids"] = [
            area_id for area_id, room in rooms.items() if room.get("roommind_schedule_id") == schedule_id
        ]
    connection.send_result(msg["id"], {"schedules": schedules})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/schedules/save",
        vol.Optional("schedule_id", default=""): str,
        vol.Required("name"): str,
        vol.Required("days"): dict,
        vol.Required("area_ids"): [str],
        vol.Required("revision"): vol.All(int, vol.Range(min=0)),
    }
)
@websocket_api.async_response
async def websocket_save_schedule(hass: HomeAssistant, connection: ActiveConnection, msg: dict) -> None:
    """Validate and atomically save a reusable schedule and assignments."""
    store = get_store(hass)
    try:
        schedule = validate_schedule(msg["name"], msg["days"])
        schedule_id = msg.get("schedule_id") or uuid.uuid4().hex
        if msg.get("schedule_id") and schedule_id not in store.get_schedules():
            raise RoomMindValidationError("schedule_gone", "This schedule no longer exists. Reload the schedule list.")
        saved = await store.async_save_schedule(schedule_id, schedule, msg["area_ids"], msg["revision"])
    except ValueError as err:
        _send_validation_error(connection, msg["id"], "invalid_schedule", err)
        return
    coordinator = _get_coordinator(hass)
    if coordinator:
        await coordinator.async_request_refresh()
    connection.send_result(msg["id"], {"schedule": saved})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/schedules/delete",
        vol.Required("schedule_id"): str,
        vol.Required("revision"): vol.All(int, vol.Range(min=1)),
    }
)
@websocket_api.async_response
async def websocket_delete_schedule(hass: HomeAssistant, connection: ActiveConnection, msg: dict) -> None:
    """Delete a schedule only once all rooms have been unassigned."""
    try:
        await get_store(hass).async_delete_schedule(msg["schedule_id"], msg["revision"])
    except ValueError as err:
        _send_validation_error(connection, msg["id"], "invalid_schedule", err)
        return
    connection.send_result(msg["id"], {"success": True})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/schedules/import",
        vol.Required("entity_id"): str,
        vol.Required("fallback_heat"): vol.Coerce(float),
        vol.Required("fallback_cool"): vol.Coerce(float),
    }
)
@websocket_api.async_response
async def websocket_import_schedule(hass: HomeAssistant, connection: ActiveConnection, msg: dict) -> None:
    """Read an HA helper into an unassigned draft; do not modify the helper."""
    from ..utils.schedule_utils import read_schedule_blocks
    from ..utils.temp_utils import ha_temp_to_celsius

    blocks = await read_schedule_blocks(hass, msg["entity_id"])
    state = hass.states.get(msg["entity_id"])
    if blocks is None:
        _send_error(
            connection,
            msg["id"],
            "invalid_schedule",
            "helper_unreadable",
            "Cannot read that Home Assistant schedule helper.",
        )
        return
    name = state.attributes.get("friendly_name", msg["entity_id"]) if state else msg["entity_id"]
    try:
        draft = import_helper_blocks(
            name, blocks, msg["fallback_heat"], msg["fallback_cool"], partial(ha_temp_to_celsius, hass)
        )
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        _send_validation_error(connection, msg["id"], "invalid_schedule", err)
        return
    connection.send_result(msg["id"], {"schedule": {**draft, "id": "", "revision": 0, "area_ids": []}})
