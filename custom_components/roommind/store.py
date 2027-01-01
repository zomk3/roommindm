"""Room persistence layer for RoomMind."""

from __future__ import annotations

import copy
import logging
from typing import Any, cast

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    DEFAULT_CO2_THRESHOLD,
    DEFAULT_COMFORT_COOL,
    DEFAULT_COMFORT_HEAT,
    DEFAULT_COVERS_OUTDOOR_MIN_TEMP,
    DEFAULT_ECO_COOL,
    DEFAULT_ECO_HEAT,
    DEFAULT_EXTERNAL_HEAT_COOLDOWN,
    DEFAULT_EXTERNAL_HEAT_DELTA_OFF,
    DEFAULT_EXTERNAL_HEAT_DELTA_ON,
    DEFAULT_EXTERNAL_HEAT_POWER_THRESHOLD,
    DEFAULT_HEAT_SOURCE_AC_MIN_OUTDOOR,
    DEFAULT_HEAT_SOURCE_OUTDOOR_THRESHOLD,
    DEFAULT_HEAT_SOURCE_PRIMARY_DELTA,
    DEFAULT_OCCUPANCY_ECO_DELAY_MINUTES,
    DEFAULT_OVERRIDE_DURATION_MINUTES,
    DEFAULT_ROOM_FAN_MODE,
    DOMAIN,
    HEAT_SOURCE_MODES,
    OVERRIDE_DURATION_SCHEDULE,
    presence_override_from_legacy,
)
from .errors import RoomMindValidationError
from .utils.device_utils import (
    devices_to_legacy,
    ensure_room_has_devices,
    get_room_heating_system_type,
    legacy_to_devices,
    migrate_heat_pump_devices,
    shared_device_entry,
    with_device_changes,
)
from .utils.settings_resolver import default_preheat_max_minutes

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
STORAGE_KEY = DOMAIN


def _migrate_room_temps(room: dict) -> dict:
    """Migrate legacy single comfort/eco temps to split heat/cool fields.

    In a cool_only room the single value is the cooling target.
    """
    cool_only = room.get("climate_mode") == "cool_only"
    if "comfort_heat" not in room:
        room["comfort_heat"] = room.get("comfort_temp", DEFAULT_COMFORT_HEAT)
    if "comfort_cool" not in room:
        room["comfort_cool"] = room.get("comfort_temp", DEFAULT_COMFORT_COOL) if cool_only else DEFAULT_COMFORT_COOL
    if "eco_heat" not in room:
        room["eco_heat"] = room.get("eco_temp", DEFAULT_ECO_HEAT)
    if "eco_cool" not in room:
        room["eco_cool"] = room.get("eco_temp", DEFAULT_ECO_COOL) if cool_only else DEFAULT_ECO_COOL
    return room


def _single_temps_to_cool_side(target: dict, config: dict, climate_mode: str) -> None:
    """A legacy/API caller that sends only comfort_temp/eco_temp to a cool_only room means the cooling target."""
    if climate_mode != "cool_only":
        return
    if "comfort_temp" in config and "comfort_cool" not in config:
        target["comfort_cool"] = config["comfort_temp"]
    if "eco_temp" in config and "eco_cool" not in config:
        target["eco_cool"] = config["eco_temp"]


def _migrate_override_fields(room: dict) -> dict:
    """Migrate legacy single override_temp to split override_heat/override_cool."""
    if "override_temp" not in room:
        return room
    legacy = room.pop("override_temp")
    if legacy is None or room.get("override_heat") is not None or room.get("override_cool") is not None:
        return room
    climate_mode = room.get("climate_mode", "auto")
    legacy = float(legacy)
    if climate_mode == "cool_only":
        room["override_heat"] = None
        room["override_cool"] = legacy
    elif climate_mode == "heat_only":
        room["override_heat"] = legacy
        room["override_cool"] = None
    else:
        room["override_heat"] = legacy
        room["override_cool"] = max(legacy, room.get("comfort_cool", DEFAULT_COMFORT_COOL))
    return room


def _migrate_mold_intensity(room: dict) -> None:
    """Inherit is ``None`` on room level; older versions stored ``""``."""
    if room.get("mold_prevention_intensity") == "":
        room["mold_prevention_intensity"] = None


def _migrate_dehumidifier_upper(room: dict) -> None:
    """The dehumidifier's upper bound is the room's ``humidity_max``: carry an old value over, drop the key.

    Only a room with a dehumidifier carries it over: every room stored a default bound, and
    taking it where no dehumidifier ran would switch on the room's humidity control.
    """
    upper = room.pop("dehumidifier_upper_bound", None)
    has_dehumidifier = bool(room.get("dehumidifier_entity")) or bool(room.get("dehumidifier_enabled"))
    if room.get("humidity_max") is None and upper is not None and has_dehumidifier:
        room["humidity_max"] = upper


def _migrate_room(room: dict) -> dict:
    """Apply all read-time migrations (safety net)."""
    _migrate_room_temps(room)
    _migrate_mold_intensity(room)
    _migrate_override_fields(room)
    room.setdefault("heat_source_schedules", [])
    room.setdefault("heat_source_schedule_selector_entity", "")
    room.setdefault("heat_source_override", None)
    room.setdefault("heat_source_override_until", None)
    if room["heat_source_override"] not in HEAT_SOURCE_MODES:
        room["heat_source_override"] = None
        room["heat_source_override_until"] = None
    migrate_heat_pump_devices(room.get("devices", []))
    ensure_room_has_devices(room)
    _migrate_dehumidifier_upper(room)
    room.setdefault("learning_enabled", True)
    room.setdefault("ac_morning_boost", False)
    return room


# Key of the store in hass.data[DOMAIN]; one store serves the config entry and the websocket API
DATA_STORE = "store"


def _copy_json[T](value: T) -> T:
    """Deep copy of stored data. Rooms are read many times per cycle; ``copy.deepcopy`` takes several times as long."""
    kind = type(value)
    copied: Any
    if kind is dict:
        copied = {k: _copy_json(v) for k, v in cast(dict, value).items()}
    elif kind is list:
        copied = [_copy_json(v) for v in cast(list, value)]
    elif kind in _IMMUTABLE:
        return value
    else:
        copied = copy.deepcopy(value)
    return cast(T, copied)


_IMMUTABLE = frozenset((str, int, float, bool, type(None)))
_ORPHAN_SETTINGS_KEYS = ("heating_threshold", "cooling_threshold")
_LEGACY_PRESENCE_OVERRIDE_KEYS = ("presence_clears_override", "presence_ends_override")


# Former global room lists, now one flag per room: key -> (room flag, value for a room named in the list)
_LEGACY_ROOM_LISTS = {
    "learning_disabled_rooms": ("learning_enabled", False),
    "ac_morning_boost_rooms": ("ac_morning_boost", True),
}


def _apply_legacy_room_lists(settings: dict, rooms: dict[str, dict]) -> bool:
    """Move the legacy room lists from ``settings`` onto the rooms and drop them. Returns True on change.

    A room named in a list gets the flag value of the list; every other room the opposite.
    An empty ``ac_morning_boost_rooms`` therefore means no room, as it always did.
    """
    found = [key for key in _LEGACY_ROOM_LISTS if key in settings]
    for key in found:
        flag, listed_value = _LEGACY_ROOM_LISTS[key]
        listed = set(settings.pop(key) or [])
        for area_id, room in rooms.items():
            room[flag] = listed_value if area_id in listed else not listed_value
    return bool(found)


def _migrate_settings(settings: dict, rooms: dict[str, dict] | None = None) -> bool:
    """Fold the two presence override booleans into ``presence_override``, the room lists onto the rooms.

    Returns True on change.
    """
    changed = _apply_legacy_room_lists(settings, rooms if rooms is not None else {})
    if not any(k in settings for k in _LEGACY_PRESENCE_OVERRIDE_KEYS):
        return changed
    if "presence_override" not in settings:
        settings["presence_override"] = presence_override_from_legacy(settings)
    for key in _LEGACY_PRESENCE_OVERRIDE_KEYS:
        settings.pop(key, None)
    return True


def _migrate_window_close_delay(rooms: dict[str, dict]) -> bool:
    """The close delay is a global setting only: drop the value rooms used to store."""
    had = [room for room in rooms.values() if "window_close_delay" in room]
    for room in had:
        del room["window_close_delay"]
    return bool(had)


class RoomMindStore:
    """Manage room configuration storage for RoomMind."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialise the store."""
        self._store: Store[dict] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._data: dict[str, dict] = {}
        self._settings: dict = {}
        self._thermal_data: dict = {}
        self._schedules: dict[str, dict] = {}

    async def async_load(self) -> None:
        """Load room data from the HA store."""
        stored = await self._store.async_load()
        if stored and "rooms" in stored:
            self._data = stored["rooms"]
        else:
            self._data = {}

        self._settings = stored.get("settings", {}) if stored else {}
        self._thermal_data = stored.get("thermal_data", {}) if stored else {}
        self._schedules = stored.get("reusable_schedules", {}) if stored else {}

        # One-time migrations (combined into single pass + single save)
        device_migrated = 0
        hp_migrated = 0
        override_migrated = 0
        upper_migrated = 0
        for room in self._data.values():
            if "dehumidifier_upper_bound" in room:
                _migrate_dehumidifier_upper(room)
                upper_migrated += 1
            if "devices" not in room:
                ensure_room_has_devices(room)
                device_migrated += 1
            if migrate_heat_pump_devices(room.get("devices", [])):
                t, a = devices_to_legacy(room["devices"])
                room["thermostats"] = t
                room["acs"] = a
                hp_migrated += 1
            if "override_temp" in room:
                _migrate_room_temps(room)
                _migrate_override_fields(room)
                override_migrated += 1
        orphan_settings_removed = [k for k in _ORPHAN_SETTINGS_KEYS if self._settings.pop(k, None) is not None]
        settings_migrated = _migrate_settings(self._settings, self._data)
        delay_migrated = _migrate_window_close_delay(self._data)
        if (
            device_migrated
            or hp_migrated
            or override_migrated
            or upper_migrated
            or orphan_settings_removed
            or settings_migrated
            or delay_migrated
        ):
            await self._async_save()
        if device_migrated:
            _LOGGER.info("Migrated %d room(s) to unified device model", device_migrated)
        if hp_migrated:
            _LOGGER.info("Migrated %d room(s) from heat_pump to ac device type", hp_migrated)
        if override_migrated:
            _LOGGER.info("Migrated %d room(s) to split override heat/cool", override_migrated)
        if upper_migrated:
            _LOGGER.info("Migrated %d room(s): the dehumidifier upper bound is now humidity_max", upper_migrated)
        if settings_migrated:
            _LOGGER.info("Migrated settings (presence override, room lists) to their new places")
        if orphan_settings_removed:
            _LOGGER.info("Removed orphan setting(s): %s", ", ".join(orphan_settings_removed))

    async def _async_save(self) -> None:
        """Persist current room data to the HA store."""
        await self._store.async_save(
            {
                "rooms": self._data,
                "settings": self._settings,
                "thermal_data": self._thermal_data,
                "reusable_schedules": self._schedules,
            }
        )

    def get_rooms(self) -> dict[str, dict]:
        """Return a deep copy of all rooms (with migration applied)."""
        rooms = _copy_json(self._data)
        for room in rooms.values():
            _migrate_room(room)
        return rooms

    def get_room(self, area_id: str) -> dict | None:
        """Return a deep copy of a single room by area ID, or None if not found."""
        room = self._data.get(area_id)
        if room is None:
            return None
        result = _copy_json(room)
        _migrate_room(result)
        return result

    def get_settings(self) -> dict:
        """Return a deep copy of global settings."""
        return _copy_json(self._settings)

    async def async_save_settings(self, changes: dict) -> dict:
        """Merge changes into global settings and persist.

        Persons dropped from the global presence persons also leave every room.
        """
        if "presence_persons" in changes:
            kept = set(changes["presence_persons"])
            for room in self._data.values():
                room_persons = room.get("presence_persons")
                if room_persons and not kept.issuperset(room_persons):
                    room["presence_persons"] = [p for p in room_persons if p in kept]
        # Legacy room lists (older clients) become room flags and are never stored
        changes = dict(changes)
        for key, (flag, listed_value) in _LEGACY_ROOM_LISTS.items():
            if key in changes:
                listed = set(changes.pop(key) or [])
                for area_id, room in self._data.items():
                    room[flag] = listed_value if area_id in listed else not listed_value
        self._settings.update(changes)
        await self._async_save()
        return dict(self._settings)

    def legacy_room_lists(self) -> dict[str, list[str]]:
        """Compatibility output: the former global room lists, derived from the room flags."""
        rooms = self.get_rooms()
        return {
            "learning_disabled_rooms": [a for a, r in rooms.items() if not r["learning_enabled"]],
            "ac_morning_boost_rooms": [a for a, r in rooms.items() if r["ac_morning_boost"]],
        }

    def get_schedules(self) -> dict[str, dict]:
        """Return reusable schedules, with detached values."""
        return copy.deepcopy(self._schedules)

    async def async_save_schedule(self, schedule_id: str, schedule: dict, area_ids: list[str], revision: int) -> dict:
        """Save a schedule and its linked room assignments in one storage write.

        Revisions prevent an older browser from overwriting another editor.
        No mutation happens until all references and the revision are checked.
        """
        existing = self._schedules.get(schedule_id)
        if revision != (existing or {}).get("revision", 0):
            raise RoomMindValidationError(
                "schedule_changed", "This schedule changed in another window. Reload it before saving."
            )
        if any(area_id not in self._data or self._data[area_id].get("is_outdoor") for area_id in area_ids):
            raise RoomMindValidationError("schedule_rooms", "Choose configured indoor rooms only.")
        saved = copy.deepcopy(schedule)
        saved["id"] = schedule_id
        saved["revision"] = revision + 1
        self._schedules[schedule_id] = saved
        affected: set[str] = set()
        for area_id, room in self._data.items():
            if area_id in area_ids:
                previous = room.get("roommind_schedule_id", "")
                if previous and previous != schedule_id:
                    affected.add(previous)
                room["roommind_schedule_id"] = schedule_id
            elif room.get("roommind_schedule_id") == schedule_id:
                room["roommind_schedule_id"] = ""
        self._bump_schedule_revisions(affected)
        await self._async_save()
        return copy.deepcopy(saved)

    async def async_delete_schedule(self, schedule_id: str, revision: int) -> None:
        """Delete an unused schedule; assigned rooms must be detached first."""
        if schedule_id not in self._schedules or self._schedules[schedule_id]["revision"] != revision:
            raise RoomMindValidationError(
                "schedule_changed_delete", "This schedule changed in another window. Reload it before deleting."
            )
        if any(room.get("roommind_schedule_id") == schedule_id for room in self._data.values()):
            raise RoomMindValidationError(
                "schedule_in_use", "Unassign all rooms and save before deleting this schedule."
            )
        del self._schedules[schedule_id]
        await self._async_save()

    def _bump_schedule_revisions(self, schedule_ids: set[str]) -> None:
        """Invalidate drafts when assignments change outside their editor."""
        for schedule_id in schedule_ids:
            if schedule_id in self._schedules:
                self._schedules[schedule_id]["revision"] += 1

    def get_thermal_data(self) -> dict:
        """Return a deep copy of thermal learning data."""
        return _copy_json(self._thermal_data)

    async def async_save_thermal_data(self, data: dict) -> None:
        """Replace thermal learning data and persist."""
        self._thermal_data = data
        await self._async_save()

    async def async_clear_thermal_data_room(self, area_id: str) -> None:
        """Clear thermal learning data for a single room."""
        self._thermal_data.pop(area_id, None)
        await self._async_save()

    async def async_clear_all_thermal_data(self) -> None:
        """Clear all thermal learning data."""
        self._thermal_data = {}
        await self._async_save()

    @staticmethod
    def _sync_devices(room: dict, config: dict) -> None:
        """Bidirectional sync between devices[] and legacy thermostats/acs fields.

        Used for the UPDATE path only. Presence check (not truthiness) on
        ``"devices" in config`` so that sending ``devices=[]`` still triggers
        the devices→legacy sync.
        """
        if "devices" in config:
            # New frontend: devices is source of truth -> regenerate legacy.
            # Also derive heating_system_type from devices (ignore any sent value).
            t, a = devices_to_legacy(room["devices"])
            room["thermostats"] = t
            room["acs"] = a
            room["heating_system_type"] = get_room_heating_system_type(room["devices"])
        elif "thermostats" in config or "acs" in config:
            # Old frontend: legacy is source of truth -> regenerate devices
            room["devices"] = legacy_to_devices(
                room.get("thermostats", []),
                room.get("acs", []),
                room.get("heating_system_type", ""),
            )

    def _merge_room(self, area_id: str, config: dict) -> dict:
        """Merge config changes into an existing room."""
        existing = self._data[area_id]
        for key, value in config.items():
            if key != "area_id":
                existing[key] = value
        # Sync legacy fields from split fields for backward compat
        if "comfort_heat" in config:
            existing["comfort_temp"] = config["comfort_heat"]
        if "eco_heat" in config:
            existing["eco_temp"] = config["eco_heat"]
        # Reverse-sync: legacy callers sending only comfort_temp/eco_temp
        if "comfort_temp" in config and "comfort_heat" not in config:
            existing["comfort_heat"] = config["comfort_temp"]
        if "eco_temp" in config and "eco_heat" not in config:
            existing["eco_heat"] = config["eco_temp"]
        _single_temps_to_cool_side(existing, config, existing.get("climate_mode", "auto"))
        # Directional device sync
        self._sync_devices(existing, config)
        return existing

    def _create_room(self, area_id: str, config: dict) -> dict:
        """Create a new room with defaults and device sync."""
        # Derive split fields from legacy if needed
        comfort_heat = config.get("comfort_heat", config.get("comfort_temp", DEFAULT_COMFORT_HEAT))
        eco_heat = config.get("eco_heat", config.get("eco_temp", DEFAULT_ECO_HEAT))
        room = {
            "area_id": area_id,
            "devices": config.get("devices", []),
            "temperature_sensor": config.get("temperature_sensor", ""),
            "humidity_sensor": config.get("humidity_sensor", ""),
            "dehumidifier_entity": config.get("dehumidifier_entity", ""),
            "dehumidifier_enabled": config.get("dehumidifier_enabled", False),
            "dehumidifier_lower_bound": config.get("dehumidifier_lower_bound", 50),
            "mold_prevention_heating": config.get("mold_prevention_heating", True),
            "ventilation_hint_enabled": config.get("ventilation_hint_enabled", True),
            "dehumidifier_tank_sensor": config.get("dehumidifier_tank_sensor", ""),
            "dehumidifier_device_target": config.get("dehumidifier_device_target"),
            "dehumidifier_power_sensor": config.get("dehumidifier_power_sensor", ""),
            "dehumidifier_switch": config.get("dehumidifier_switch", ""),
            "preheat_max_minutes": config.get(
                "preheat_max_minutes",
                default_preheat_max_minutes(
                    "underfloor"
                    if get_room_heating_system_type(config.get("devices", [])) == "underfloor"
                    or config.get("heating_system_type") == "underfloor"
                    else None
                ),
            ),
            "occupancy_sensors": config.get("occupancy_sensors", []),
            "occupancy_eco_enabled": config.get("occupancy_eco_enabled", False),
            "occupancy_eco_delay": config.get("occupancy_eco_delay", DEFAULT_OCCUPANCY_ECO_DELAY_MINUTES),
            "preheat_enabled": config.get("preheat_enabled", True),
            "price_shift": config.get("price_shift", 0.0),
            "follow_device_setpoint": config.get("follow_device_setpoint", False),
            "climate_mode": config.get("climate_mode", "auto"),
            "cooling_interlock_entities": config.get("cooling_interlock_entities", []),
            "cooling_interlock_delay": config.get("cooling_interlock_delay", 300),
            "cooling_interlock_deadband": config.get("cooling_interlock_deadband", 0.3),
            "schedules": config.get("schedules", []),
            "schedule_selector_entity": config.get("schedule_selector_entity", ""),
            "roommind_schedule_id": config.get("roommind_schedule_id", ""),
            "window_sensors": config.get("window_sensors", []),
            "window_open_delay": config.get("window_open_delay", 0),
            "comfort_temp": comfort_heat,
            "eco_temp": eco_heat,
            "comfort_heat": comfort_heat,
            "comfort_cool": config.get("comfort_cool", DEFAULT_COMFORT_COOL),
            "eco_heat": eco_heat,
            "eco_cool": config.get("eco_cool", DEFAULT_ECO_COOL),
            # Nobody home with presence_away_action "away"; None = eco
            "away_heat": config.get("away_heat"),
            "away_cool": config.get("away_cool"),
            "presence_persons": config.get("presence_persons", []),
            "display_name": config.get("display_name", ""),
            "heating_system_type": config.get("heating_system_type", ""),
            "covers": config.get("covers", []),
            "covers_auto_enabled": config.get("covers_auto_enabled", False),
            "covers_deploy_threshold": config.get("covers_deploy_threshold", 1.5),
            "covers_min_position": config.get("covers_min_position", 0),
            "covers_outdoor_min_temp": config.get("covers_outdoor_min_temp", DEFAULT_COVERS_OUTDOOR_MIN_TEMP),
            "covers_override_minutes": config.get("covers_override_minutes", 60),
            "cover_schedules": config.get("cover_schedules", []),
            "cover_schedule_selector_entity": config.get("cover_schedule_selector_entity", ""),
            "cover_orientations": config.get("cover_orientations", {}),
            "covers_night_close": config.get("covers_night_close", False),
            "covers_night_close_elevation": config.get("covers_night_close_elevation", 0),
            "covers_night_close_offset_minutes": config.get("covers_night_close_offset_minutes", 0),
            "covers_night_position": config.get("covers_night_position", 0),
            "covers_snap_deploy": config.get("covers_snap_deploy", False),
            "covers_window_hold": config.get("covers_window_hold", False),
            "cover_min_positions": config.get("cover_min_positions", {}),
            "ignore_presence": config.get("ignore_presence", False),
            "external_heat_sensors": config.get("external_heat_sensors", []),
            "external_heat_delta_on": config.get("external_heat_delta_on", DEFAULT_EXTERNAL_HEAT_DELTA_ON),
            "external_heat_delta_off": config.get("external_heat_delta_off", DEFAULT_EXTERNAL_HEAT_DELTA_OFF),
            "external_heat_power_threshold": config.get(
                "external_heat_power_threshold", DEFAULT_EXTERNAL_HEAT_POWER_THRESHOLD
            ),
            "external_heat_cooldown": config.get("external_heat_cooldown", DEFAULT_EXTERNAL_HEAT_COOLDOWN),
            "is_outdoor": config.get("is_outdoor", False),
            "valve_protection_exclude": config.get("valve_protection_exclude", []),
            "heat_source_orchestration": config.get("heat_source_orchestration", False),
            "heat_source_primary_delta": config.get("heat_source_primary_delta", DEFAULT_HEAT_SOURCE_PRIMARY_DELTA),
            "heat_source_outdoor_threshold": config.get(
                "heat_source_outdoor_threshold", DEFAULT_HEAT_SOURCE_OUTDOOR_THRESHOLD
            ),
            "heat_source_ac_min_outdoor": config.get("heat_source_ac_min_outdoor", DEFAULT_HEAT_SOURCE_AC_MIN_OUTDOOR),
            "heat_source_price_aware": config.get("heat_source_price_aware", False),
            "heat_source_schedules": config.get("heat_source_schedules", []),
            "heat_source_schedule_selector_entity": config.get("heat_source_schedule_selector_entity", ""),
            "heat_source_override": config.get("heat_source_override"),
            "heat_source_override_until": config.get("heat_source_override_until"),
            "climate_control_enabled": config.get("climate_control_enabled", True),
            "learning_enabled": config.get("learning_enabled", True),
            "ac_morning_boost": config.get("ac_morning_boost", False),
            "co2_sensor": config.get("co2_sensor", ""),
            "co2_threshold": config.get("co2_threshold", DEFAULT_CO2_THRESHOLD),
            "voc_sensor": config.get("voc_sensor", ""),
            "voc_threshold": config.get("voc_threshold"),
            "ventilation_entity": config.get("ventilation_entity", ""),
            "humidity_max": config.get("humidity_max"),
            "humidity_min": config.get("humidity_min"),
            "humidifier_entity": config.get("humidifier_entity", ""),
            "solar_sensor": config.get("solar_sensor", ""),
            "room_fan_entity": config.get("room_fan_entity", ""),
            "room_fan_mode": config.get("room_fan_mode", DEFAULT_ROOM_FAN_MODE),
            # Quiet hours per fan: off by default; the general times unless the room has its own
            "ventilation_quiet_enabled": config.get("ventilation_quiet_enabled", False),
            "ventilation_quiet_custom": config.get("ventilation_quiet_custom", False),
            "ventilation_quiet_start": config.get("ventilation_quiet_start", ""),
            "ventilation_quiet_end": config.get("ventilation_quiet_end", ""),
            "room_fan_quiet_enabled": config.get("room_fan_quiet_enabled", False),
            "room_fan_quiet_custom": config.get("room_fan_quiet_custom", False),
            "room_fan_quiet_start": config.get("room_fan_quiet_start", ""),
            "room_fan_quiet_end": config.get("room_fan_quiet_end", ""),
            "ac_dry_enabled": config.get("ac_dry_enabled", True),
            "override_duration_mode": config.get("override_duration_mode", OVERRIDE_DURATION_SCHEDULE),
            "override_duration_minutes": config.get("override_duration_minutes", DEFAULT_OVERRIDE_DURATION_MINUTES),
            "mold_enabled": config.get("mold_enabled", True),
            "mold_prevention_intensity": config.get("mold_prevention_intensity"),
        }
        _single_temps_to_cool_side(room, config, room["climate_mode"])
        # Directional device sync for new rooms (truthiness check, not just presence)
        if "devices" in config and config["devices"]:
            t, a = devices_to_legacy(room["devices"])
            room["thermostats"] = t
            room["acs"] = a
            room["heating_system_type"] = get_room_heating_system_type(room["devices"])
        elif "thermostats" in config or "acs" in config:
            room["thermostats"] = config.get("thermostats", [])
            room["acs"] = config.get("acs", [])
            room["devices"] = legacy_to_devices(
                room["thermostats"],
                room["acs"],
                room.get("heating_system_type", ""),
            )
        # Ensure legacy keys always exist (for backward compat)
        room.setdefault("thermostats", [])
        room.setdefault("acs", [])
        return room

    async def async_save_room(self, area_id: str, config: dict) -> dict:
        """Create or update room configuration for an area."""
        return (await self.async_save_rooms({area_id: config}))[area_id]

    async def async_save_rooms(self, configs: dict[str, dict]) -> dict[str, dict]:
        """Create or update several rooms at once: nobody sees only some of them changed."""
        saved = {area_id: self._apply_room(area_id, config) for area_id, config in configs.items()}
        await self._async_save()
        return saved

    def _apply_room(self, area_id: str, config: dict) -> dict:
        previous = self._data.get(area_id, {}).get("roommind_schedule_id", "")
        before = {d.get("entity_id"): d for d in self._data.get(area_id, {}).get("devices", [])}
        if area_id in self._data:
            room = self._merge_room(area_id, config)
        else:
            room = self._create_room(area_id, config)
            self._data[area_id] = room
        current = room.get("roommind_schedule_id", "")
        if previous != current:
            self._bump_schedule_revisions({previous, current})
        if any(key in config for key in ("devices", "thermostats", "acs")):
            self._align_shared_devices(area_id, room, before)
        return room

    def _align_shared_devices(self, area_id: str, room: dict, before: dict[str | None, dict]) -> None:
        """One device in several rooms has one set of settings (#276).

        Added to another room it brings the ones it has, changed in one room they change in all.
        Only what this save changes: the panel sends every device of a room with each change, and
        a room that merely lists the device must not hand its defaults to the one driving it.
        """
        others = [r for a, r in self._data.items() if a != area_id]
        for i, device in enumerate(room.get("devices", [])):
            eid = device.get("entity_id")
            same = [(r, j) for r in others for j, d in enumerate(r.get("devices", [])) if d.get("entity_id") == eid]
            if not same:
                continue
            if eid not in before:
                other, j = same[0]
                self._set_device(room, i, shared_device_entry(device, other["devices"][j]))
                continue
            for other, j in same:
                self._set_device(other, j, with_device_changes(other["devices"][j], before[eid], device))

    @staticmethod
    def _set_device(room: dict, index: int, device: dict) -> None:
        if room["devices"][index] == device:
            return
        room["devices"] = [device if i == index else d for i, d in enumerate(room["devices"])]
        room["thermostats"], room["acs"] = devices_to_legacy(room["devices"])
        room["heating_system_type"] = get_room_heating_system_type(room["devices"])

    async def async_update_room(self, area_id: str, changes: dict) -> dict:
        """Merge changes into an existing room. Raises KeyError if not found.

        Note: Does NOT perform device sync (devices <-> thermostats/acs).
        Use async_save_room() for changes involving device fields.
        """
        if area_id not in self._data:
            raise KeyError(f"Room '{area_id}' not found")

        # Prevent overriding the area_id
        changes = {k: v for k, v in changes.items() if k != "area_id"}
        if ("override_heat" in changes or "override_cool" in changes) and "override_home_seen" not in changes:
            # A new or cleared override starts unarmed for presence_ends_override
            changes["override_home_seen"] = False

        previous = self._data[area_id].get("roommind_schedule_id", "")
        self._data[area_id].update(changes)
        current = self._data[area_id].get("roommind_schedule_id", "")
        if previous != current:
            self._bump_schedule_revisions({previous, current})
        await self._async_save()
        return self._data[area_id]

    async def async_delete_room(self, area_id: str) -> None:
        """Delete a room. Raises KeyError if not found."""
        if area_id not in self._data:
            raise KeyError(f"Room '{area_id}' not found")

        self._bump_schedule_revisions({self._data[area_id].get("roommind_schedule_id", "")})
        del self._data[area_id]
        await self._async_save()


def get_store(hass: HomeAssistant) -> RoomMindStore:
    """Return the loaded RoomMind store (shared by the config entry and the websocket API)."""
    store: RoomMindStore = hass.data[DOMAIN][DATA_STORE]
    return store


def find_store(hass: HomeAssistant) -> RoomMindStore | None:
    """Return the RoomMind store, None before the integration has loaded it."""
    store: RoomMindStore | None = hass.data.get(DOMAIN, {}).get(DATA_STORE)
    return store
