"""Module-level helpers several coordinator parts use."""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar

from ..const import DEFAULT_OUTDOOR_HEATING_MAX, is_override_active, is_override_off
from ..control.mpc_controller import ac_boost_delta, ac_boost_limit
from ..utils.device_utils import get_ac_eids, get_max_boosts


def has_air_quality_sensor(room: dict) -> bool:
    """Whether a room judges its air (CO2 or VOC sensor, not outdoor) and gets the air quality entity."""
    return bool(room.get("co2_sensor") or room.get("voc_sensor")) and not room.get("is_outdoor", False)


_NO_AIR_QUALITY: dict[str, Any] = {
    "co2": None,
    "voc": None,
    "air_quality_bad": False,
    "air_quality_reason": None,
    "ventilation_active": False,
}


_NO_HUMIDITY_CONTROL: dict[str, Any] = {
    "humidity_high": False,
    "humidity_low": False,
    "humidity_ventilate": False,
    "humidity_vent_blocked": False,
    "dehumidifier_active": False,
    "humidifier_active": False,
    "ac_dry_active": False,
    "ac_dry_entities": [],
}


def _get_area_name(hass: HomeAssistant, area_id: str) -> str:
    """Get human-readable area name from area registry."""
    try:
        area_reg = ar.async_get(hass)
        area = area_reg.async_get_area(area_id)
        return area.name if area else area_id
    except (KeyError, AttributeError, TypeError):  # no area registry loaded
        return area_id


def _heating_max(settings: dict) -> float:
    """The global outdoor heating limit (°C)."""
    return float(settings.get("outdoor_heating_max", DEFAULT_OUTDOOR_HEATING_MAX))


def _ac_boost_limits(devices: list[dict], direct_eids: set[str], settings: dict) -> dict[str, float]:
    """How far past the target each proportional AC may be set, as async_apply() caps it (#576, #601)."""
    slider = ac_boost_delta(settings.get("comfort_weight", 70))
    own = get_max_boosts(devices)
    return {eid: ac_boost_limit(slider, own.get(eid)) for eid in get_ac_eids(devices) if eid not in direct_eids}


def _held_off_acs(room: dict) -> set[str]:
    """ACs of a room held off since a device was switched off on the device (#637)."""
    if not (is_override_active(room) and is_override_off(room)):
        return set()
    return set(get_ac_eids(room.get("devices", [])))


def _changed_age(state: Any) -> float | None:
    """Seconds since the device's state last changed, None if HA does not tell."""
    changed = getattr(state, "last_changed", None)
    if not isinstance(changed, datetime):
        return None
    return max(0.0, time.time() - changed.timestamp())


# Marks a room without a shared device in _observe_and_train(): it gets what it commands
_OWN_MODE = object()
