"""Resolve settings a room inherits from the global settings or from defaults.

One declarative table says, per key, where a room's effective value comes from.
Rule: on room level ``None`` (or an empty list for persons) means "inherit".

Sources:
    ``room``     the room sets the value itself
    ``global``   inherited from the global settings
    ``default``  built-in default
    ``eco``      away temperatures only: unset, so the room follows its eco temperature
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NamedTuple

from ..const import (
    DEFAULT_DEHUMIDIFIER_UPPER,
    DEFAULT_ECO_COOL,
    DEFAULT_ECO_HEAT,
    DEFAULT_OVERRIDE_DURATION_MINUTES,
    DEFAULT_PREHEAT_MAX_MINUTES,
    DEFAULT_PREHEAT_MAX_MINUTES_UNDERFLOOR,
    OVERRIDE_DURATION_SCHEDULE,
)

SOURCE_ROOM = "room"
SOURCE_GLOBAL = "global"
SOURCE_DEFAULT = "default"
SOURCE_ECO = "eco"

DEFAULT_MOLD_PREVENTION_INTENSITY = "medium"


class Resolved(NamedTuple):
    """An effective value and where it comes from."""

    value: Any
    source: str


def default_preheat_max_minutes(system: str | None) -> int:
    """Default cap of the pre-heat lead: underfloor heating is slow."""
    return DEFAULT_PREHEAT_MAX_MINUTES_UNDERFLOOR if system == "underfloor" else DEFAULT_PREHEAT_MAX_MINUTES


def _room_heating_system(room: dict) -> str | None:
    system = room.get("heating_system_type")
    if system:
        return str(system)
    # Local import: device_utils pulls in more than this module needs at import time
    from .device_utils import get_room_heating_system_type

    return get_room_heating_system_type(room.get("devices", []))


def _eco_fallback(eco_key: str, eco_default: float) -> Callable[[dict], Any]:
    def _fallback(room: dict) -> Any:
        legacy = room.get("eco_temp") if eco_key == "eco_heat" else None
        return room.get(eco_key, legacy if legacy is not None else eco_default)

    return _fallback


@dataclass(frozen=True)
class _Rule:
    room_key: str
    global_key: str | None
    default: Any = None
    default_fn: Callable[[dict], Any] | None = None
    default_source: str = SOURCE_DEFAULT
    # Room values counted as "not set" besides None (a list key: the empty list)
    unset: tuple = ()


RULES: dict[str, _Rule] = {
    "window_close_delay": _Rule("window_close_delay", "window_close_delay", 0),
    "mold_prevention_intensity": _Rule(
        "mold_prevention_intensity", "mold_prevention_intensity", DEFAULT_MOLD_PREVENTION_INTENSITY, unset=("",)
    ),
    "presence_persons": _Rule("presence_persons", "presence_persons", [], unset=([],)),
    # The dehumidifier switches on at the room's upper humidity limit (one setting, no copy)
    "dehumidifier_upper": _Rule("humidity_max", None, DEFAULT_DEHUMIDIFIER_UPPER),
    "preheat_enabled": _Rule("preheat_enabled", None, True),
    "preheat_max_minutes": _Rule(
        "preheat_max_minutes", None, default_fn=lambda room: default_preheat_max_minutes(_room_heating_system(room))
    ),
    "override_duration_mode": _Rule("override_duration_mode", None, OVERRIDE_DURATION_SCHEDULE),
    "override_duration_minutes": _Rule("override_duration_minutes", None, DEFAULT_OVERRIDE_DURATION_MINUTES),
    "away_heat": _Rule(
        "away_heat", None, default_fn=_eco_fallback("eco_heat", DEFAULT_ECO_HEAT), default_source=SOURCE_ECO
    ),
    "away_cool": _Rule(
        "away_cool", None, default_fn=_eco_fallback("eco_cool", DEFAULT_ECO_COOL), default_source=SOURCE_ECO
    ),
}


def _is_unset(rule: _Rule, value: Any) -> bool:
    return value is None or any(value == u and type(value) is type(u) for u in rule.unset)


def effective(room: dict, settings: dict, key: str) -> Resolved:
    """Effective value of *key* for *room* and its source. Raises KeyError for an unknown key."""
    rule = RULES[key]
    value = room.get(rule.room_key)
    if not _is_unset(rule, value):
        return Resolved(value, SOURCE_ROOM)
    if rule.global_key is not None:
        global_value = settings.get(rule.global_key)
        if not _is_unset(rule, global_value):
            return Resolved(global_value, SOURCE_GLOBAL)
    default = rule.default_fn(room) if rule.default_fn is not None else rule.default
    if isinstance(default, list):
        default = list(default)
    return Resolved(default, rule.default_source)


def effective_all(room: dict, settings: dict) -> dict[str, dict[str, Any]]:
    """Every inheritable key as ``{"value": ..., "source": ...}``, for ``rooms/list``."""
    return {key: effective(room, settings, key)._asdict() for key in RULES}


def preheat_max_minutes_for(room: dict, system: str | None) -> int:
    """The room's pre-heat cap; the default follows *system* when the room sets none."""
    value = room.get("preheat_max_minutes")
    return default_preheat_max_minutes(system) if value is None else value
