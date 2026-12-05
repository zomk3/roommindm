"""Module-level helpers several coordinator parts use."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar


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
