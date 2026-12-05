"""Module-level helpers several coordinator parts use."""

from __future__ import annotations

from typing import Any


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
