"""Shared helpers of the websocket commands: errors, coordinator lookup, common validators."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.core import HomeAssistant

from ..const import (
    DOMAIN,
    MAX_TARGET_TEMP,
    MIN_TARGET_TEMP,
)
from ..errors import RoomMindValidationError

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection

    from ..coordinator import RoomMindCoordinator

_LOGGER = logging.getLogger(__name__)


def _send_error(
    connection: ActiveConnection, msg_id: int, code: str, key: str, template: str, **placeholders: str
) -> None:
    """Send an error the panel shows translated (exceptions.<key> in strings.json), English otherwise."""
    connection.send_error(
        msg_id,
        code,
        template.format(**placeholders),
        translation_key=key,
        translation_domain=DOMAIN,
        translation_placeholders=placeholders or None,
    )


def _send_validation_error(connection: ActiveConnection, msg_id: int, code: str, err: Exception) -> None:
    """Send a rejected input; a RoomMindValidationError carries its translation."""
    if isinstance(err, RoomMindValidationError):
        connection.send_error(
            msg_id,
            code,
            str(err),
            translation_key=err.translation_key,
            translation_domain=DOMAIN,
            translation_placeholders=err.translation_placeholders or None,
        )
        return
    connection.send_error(msg_id, code, str(err))


def _get_coordinator(hass: HomeAssistant) -> RoomMindCoordinator | None:
    """Return the coordinator of the loaded config entry, None while RoomMind is not set up."""
    for entry in hass.config_entries.async_loaded_entries(DOMAIN):
        coordinator: RoomMindCoordinator = entry.runtime_data
        return coordinator
    return None


# Same limits as the room climate entity; also turns away nan/inf
_TARGET_TEMP = vol.All(vol.Coerce(float), vol.Range(min=MIN_TARGET_TEMP, max=MAX_TARGET_TEMP))


def _compute_anyone_home(hass: HomeAssistant, settings: dict) -> bool:
    """Return True if at least one tracked person is home (or fail-safe)."""
    from ..utils.presence_utils import is_presence_away

    return not is_presence_away(hass, {}, settings)  # all away


def _own_entity_error(entity_id: str) -> RoomMindValidationError:
    return RoomMindValidationError(
        "own_entity", "Cannot assign RoomMind's own entity '{entity_id}' to a room", entity_id=entity_id
    )


def _validate_no_own_entities(config: dict, own_prefix: str) -> RoomMindValidationError | None:
    """Check that no RoomMind-owned entities are assigned. Returns the error or None."""
    for field in ("thermostats", "acs", "window_sensors", "covers", "occupancy_sensors", "external_heat_sensors"):
        for eid in config.get(field, []):
            if eid.split(".", 1)[-1].startswith(own_prefix):
                return _own_entity_error(eid)
    for device in config.get("devices", []):
        eid = device.get("entity_id", "")
        if eid.split(".", 1)[-1].startswith(own_prefix):
            return _own_entity_error(eid)
    for field in (
        "temperature_sensor",
        "humidity_sensor",
        "co2_sensor",
        "voc_sensor",
        "ventilation_entity",
        *_HUMIDITY_DEVICE_FIELDS,
        "solar_sensor",
        "room_fan_entity",
    ):
        eid = config.get(field, "")
        if eid and eid.split(".", 1)[-1].startswith(own_prefix):
            return _own_entity_error(eid)
    return None


# Room field -> the humidifier device class that runs the other way and does not fit there
_HUMIDITY_DEVICE_FIELDS = {"dehumidifier_entity": "humidifier", "humidifier_entity": "dehumidifier"}
