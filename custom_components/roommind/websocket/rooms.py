"""Websocket commands for rooms: list, save, delete; pausing and resuming a room with its area."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from ..const import (
    CLIMATE_MODES,
    DEFAULT_CONTROL_MODE,
    DEFAULT_EXTERNAL_HEAT_DELTA_OFF,
    DEFAULT_EXTERNAL_HEAT_DELTA_ON,
    DEFAULT_OUTDOOR_HEATING_MAX,
    DOMAIN,
    EXTERNAL_HEAT_DOMAINS,
    FAN_QUIET_TIME_PATTERN,
    HUMIDITY_DEVICE_DOMAINS,
    HUMIDITY_LIMIT_GAP,
    MAX_CO2_THRESHOLD,
    MAX_HUMIDITY_MAX,
    MAX_HUMIDITY_MIN,
    MAX_OVERRIDE_DURATION_MINUTES,
    MAX_PRICE_SHIFT_K,
    MIN_CO2_THRESHOLD,
    MIN_HUMIDITY_MAX,
    MIN_HUMIDITY_MIN,
    MIN_OCCUPANCY_ECO_DELAY_MINUTES,
    MIN_OVERRIDE_DURATION_MINUTES,
    OVERRIDE_DURATION_MODES,
    ROOM_FAN_MODES,
    VENTILATION_DOMAINS,
    build_override_live,
    is_heat_source_override_active,
    is_override_suppressed,
)
from ..control.direct_valve import async_release_valve
from ..errors import RoomMindValidationError
from ..repairs import async_check_presence_persons
from ..store import get_store
from ..utils.area_utils import REST_SWITCHED_OFF, ha_floor_order, rooms_without_area
from ..utils.device_utils import (
    COIL_DRY_INHERIT,
    COIL_DRY_MODE_FAN_ONLY,
    COIL_DRY_MODES,
    COIL_DRY_ON,
    COIL_DRY_OVERRIDES,
    DEFAULT_COIL_DRY_DRAIN_MINUTES,
    DEFAULT_COIL_DRY_FAN_MODE,
    DEFAULT_COIL_DRY_MIN_COOLING_MINUTES,
    DEFAULT_COIL_DRY_MINUTES,
    HEAT_RUN_LIMIT_MAX_MINUTES,
    MAX_BOOST_MAX,
    MAX_BOOST_MIN,
    ROOM_DEVICE_KEYS,
    SETBACK_OFFSET_MAX,
    SETBACK_OFFSET_MIN,
    SETPOINT_OFFSET_MAX,
    SETPOINT_OFFSET_MIN,
    VALVE_CLOSING_MODES,
    ValveEntities,
    get_device_by_eid,
    get_valve_entities,
)
from ..utils.reusable_schedule import schedule_summary
from ..utils.settings_resolver import effective, effective_all
from .common import (
    _HUMIDITY_DEVICE_FIELDS,
    _TARGET_TEMP,
    _compute_anyone_home,
    _get_coordinator,
    _send_error,
    _send_validation_error,
    _validate_no_own_entities,
)
from .settings import _presence_override_fields

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection

    from ..store import RoomMindStore

_LOGGER = logging.getLogger(__name__)


def _validate_device_idle_action(device: dict) -> dict:
    """Enforce type-specific idle_action constraints.

    idle_action="low" lowers the setpoint to min_temp while keeping the
    device in its active hvac_mode. For ACs this would cool continuously
    toward the minimum, which is never the intent. Restrict "low" to TRVs.
    """
    if device.get("type") == "ac" and device.get("idle_action") == "low":
        raise vol.Invalid("idle_action='low' is only supported for TRVs (type='trv')")
    return device


def _validate_device_coil_dry(device: dict) -> dict:
    """Enforce that coil dry is only enabled on ACs.

    A TRV has no evaporator coil, so "on" is meaningless there. "inherit" and
    "off" stay allowed for both types so a uniform device dict is always valid.
    """
    if device.get("type") == "trv" and device.get("coil_dry") == COIL_DRY_ON:
        raise vol.Invalid("coil_dry='on' is only supported for ACs (type='ac')")
    return device


def _number_entity_or_empty(value: object) -> str:
    """A ``number.*`` entity id, or "" for none."""
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not value.startswith("number."):
        raise vol.Invalid("must be a number entity")
    return value


def _damper_entity(value: object) -> str:
    """A cover or switch in the duct between the room and a shared device (#276)."""
    entity_id = cv.entity_domain(["cover", "switch", "input_boolean"])(value)
    if entity_id.split(".", 1)[1].startswith("roommind_"):
        raise vol.Invalid("RoomMind entities cannot be used as dampers")
    return str(entity_id)


def _validate_device_valve(device: dict) -> dict:
    """Direct valve control (#413) is for TRVs.

    It takes effect once both degree entities are set, or the opening entity alone with
    ``valve_closing_mode`` ``single`` (#537).
    """
    opening, closing = device.get("valve_opening_entity"), device.get("valve_closing_entity")
    if (opening or closing) and device.get("type") != "trv":
        raise vol.Invalid("direct valve control is only supported for TRVs (type='trv')")
    if device.get("valve_closing_entity") and device.get("valve_closing_entity") == device.get("valve_opening_entity"):
        raise vol.Invalid("valve_opening_entity and valve_closing_entity must differ")
    return device


_ROOM_SAVE_FIELDS = (
    "thermostats",
    "acs",
    "devices",
    "temperature_sensor",
    "humidity_sensor",
    "dehumidifier_entity",
    "dehumidifier_enabled",
    "dehumidifier_lower_bound",
    "mold_prevention_heating",
    "ventilation_hint_enabled",
    "dehumidifier_tank_sensor",
    "dehumidifier_device_target",
    "dehumidifier_power_sensor",
    "dehumidifier_switch",
    "preheat_max_minutes",
    "occupancy_sensors",
    "occupancy_eco_enabled",
    "occupancy_eco_delay",
    "preheat_enabled",
    "price_shift",
    "follow_device_setpoint",
    "climate_mode",
    "cooling_interlock_entities",
    "cooling_interlock_delay",
    "cooling_interlock_deadband",
    "schedules",
    "schedule_selector_entity",
    "roommind_schedule_id",
    "window_sensors",
    "window_open_delay",
    "comfort_temp",
    "eco_temp",
    "comfort_heat",
    "comfort_cool",
    "eco_heat",
    "eco_cool",
    "away_heat",
    "away_cool",
    "presence_persons",
    "display_name",
    "heating_system_type",
    "covers",
    "covers_auto_enabled",
    "covers_deploy_threshold",
    "covers_min_position",
    "covers_outdoor_min_temp",
    "covers_override_minutes",
    "cover_schedules",
    "cover_schedule_selector_entity",
    "cover_orientations",
    "covers_night_close",
    "covers_night_close_elevation",
    "covers_night_close_offset_minutes",
    "covers_night_position",
    "covers_snap_deploy",
    "covers_window_hold",
    "cover_min_positions",
    "ignore_presence",
    "external_heat_sensors",
    "external_heat_delta_on",
    "external_heat_delta_off",
    "external_heat_power_threshold",
    "external_heat_cooldown",
    "is_outdoor",
    "heat_source_orchestration",
    "heat_source_primary_delta",
    "heat_source_outdoor_threshold",
    "heat_source_ac_min_outdoor",
    "heat_source_price_aware",
    "heat_source_schedules",
    "heat_source_schedule_selector_entity",
    "valve_protection_exclude",
    "climate_control_enabled",
    "learning_enabled",
    "ac_morning_boost",
    "co2_sensor",
    "co2_threshold",
    "voc_sensor",
    "voc_threshold",
    "ventilation_entity",
    "humidity_max",
    "humidity_min",
    "dehumidifier_entity",
    "humidifier_entity",
    "solar_sensor",
    "room_fan_entity",
    "room_fan_mode",
    "ventilation_quiet_enabled",
    "ventilation_quiet_custom",
    "ventilation_quiet_start",
    "ventilation_quiet_end",
    "room_fan_quiet_enabled",
    "room_fan_quiet_custom",
    "room_fan_quiet_start",
    "room_fan_quiet_end",
    "ac_dry_enabled",
    "override_duration_mode",
    "override_duration_minutes",
    "mold_enabled",
    "mold_prevention_intensity",
)

# What the dashboard card saves; the only room fields a non-admin may send
_USER_ROOM_FIELDS = frozenset(
    {
        "comfort_temp",
        "eco_temp",
        "comfort_heat",
        "comfort_cool",
        "eco_heat",
        "eco_cool",
        "climate_mode",
        "climate_control_enabled",
    }
)


def _validate_humidity_control(
    hass: HomeAssistant, area_id: str, room: dict, changed: dict, rooms: dict[str, dict]
) -> tuple[str, str] | None:
    """Check the merged room: limits apart by the gap, one role per entity, the right direction (#518).

    Returns ``(error code, message)`` or None. Checked after the merge, because the auto-save sends
    one field at a time. An entity keeps one role across all rooms: the ventilation, the
    humidity devices and the room fans (#266) run on separate controllers, which must not fight
    over one switch. The
    device class is only checked for a field sent now, so a device that reports its class
    later never blocks other saves of the room.
    """
    low, high = room.get("humidity_min"), room.get("humidity_max")
    if low is not None and high is not None and high - low < HUMIDITY_LIMIT_GAP:
        return (
            websocket_api.ERR_INVALID_FORMAT,
            f"The upper humidity limit must be at least {HUMIDITY_LIMIT_GAP} % above the lower one",
        )
    role_fields = ("ventilation_entity", *_HUMIDITY_DEVICE_FIELDS, "room_fan_entity")
    roles = [room.get(f) for f in role_fields if room.get(f)]
    if len(roles) != len(set(roles)):
        return (
            "invalid_entity",
            "An entity can only be the ventilation, the dehumidifier, the humidifier or the room fan",
        )
    for other_id, other in rooms.items():
        if other_id == area_id:
            continue
        for field in role_fields:
            eid = room.get(field)
            if eid and any(other.get(f) == eid for f in role_fields if f != field):
                return "invalid_entity", f"'{eid}' has another role in another room"
    everywhere = [room, *(other for other_id, other in rooms.items() if other_id != area_id)]
    dampers = {e for r in everywhere for d in r.get("devices", []) for e in d.get("damper_entities") or []}
    taken = {r.get(f) for r in everywhere for f in role_fields} | {e for r in everywhere for e in r.get("covers") or []}
    if both := sorted(dampers & taken):
        return "invalid_entity", f"'{both[0]}' cannot be a duct damper and have another role as well"
    for field, wrong_class in _HUMIDITY_DEVICE_FIELDS.items():
        eid = changed.get(field) or ""
        state = hass.states.get(eid) if eid.startswith("humidifier.") else None
        if state is not None and state.attributes.get("device_class") == wrong_class:
            return "invalid_entity", f"'{eid}' is a {wrong_class}"
    return None


def _validate_external_heat(room: dict) -> tuple[str, str] | None:
    """Check the merged room: a lit source must switch off below where it switched on.

    Checked after the merge like the humidity limits, because the auto-save sends one field at a
    time and a single delta must still be compared with the stored other one. The room's own
    temperature sensor cannot also be the sensor next to the stove: it would compare with itself.

    Args:
        room: the stored room with the fields of this save merged in.

    Returns ``(error code, message)`` or None.
    """
    delta_on = room.get("external_heat_delta_on", DEFAULT_EXTERNAL_HEAT_DELTA_ON)
    delta_off = room.get("external_heat_delta_off", DEFAULT_EXTERNAL_HEAT_DELTA_OFF)
    if delta_off >= delta_on:
        return (
            websocket_api.ERR_INVALID_FORMAT,
            "The off gap of a heat source sensor must be below its on gap",
        )
    room_sensor = room.get("temperature_sensor", "")
    if room_sensor and room_sensor in room.get("external_heat_sensors", []):
        return "invalid_entity", f"'{room_sensor}' is the room temperature sensor, not a heat source sensor"
    return None


def _validate_no_duplicate_devices(config: dict) -> RoomMindValidationError | None:
    """Check for duplicate entity_ids in devices[]. Returns the error or None."""
    device_eids = [d["entity_id"] for d in config.get("devices", [])]
    if len(device_eids) != len(set(device_eids)):
        return RoomMindValidationError("duplicate_devices", "devices[] contains duplicate entity_ids")
    return None


# ---------------------------------------------------------------------------
# List rooms
# ---------------------------------------------------------------------------


@websocket_api.websocket_command({vol.Required("type"): "roommind/rooms/list"})
@websocket_api.async_response
async def websocket_list_rooms(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Return all rooms with current state."""
    store = get_store(hass)
    rooms = store.get_rooms()

    # Merge live state from coordinator
    coordinator = _get_coordinator(hass)
    # If coordinator has no data yet but rooms exist, trigger an immediate refresh
    if coordinator and rooms and not coordinator.rooms:
        await coordinator.async_request_refresh()
    live_states = coordinator.rooms if coordinator else {}

    # Outdoor temperature availability gates EKF training (#301).  Surface the
    # paused state per room so the frontend can show an explanatory badge.
    outdoor_available = coordinator is not None and coordinator.outdoor_temp_effective is not None
    settings = store.get_settings()
    learning_disabled = {a for a, r in rooms.items() if not r.get("learning_enabled", True)}
    boost_anchors = settings.get("boost_applied_at", {})

    reusable_schedules = store.get_schedules()
    summaries = {sid: schedule_summary(schedule, time.time()) for sid, schedule in reusable_schedules.items()}

    # Build response: config + live state per room
    # Override fields are computed from the store (always up-to-date) rather
    # than from the coordinator (which refreshes on a 10s cycle).
    result = {}
    for area_id, room_config in rooms.items():
        room_data = dict(room_config)
        room_data["effective"] = effective_all(room_config, settings)
        schedule_id = room_config.get("roommind_schedule_id", "")
        room_data["roommind_schedule"] = summaries.get(schedule_id)
        room_data["roommind_schedule_missing"] = bool(schedule_id and schedule_id not in reusable_schedules)
        live = live_states.get(area_id, {})
        # Managed Mode rooms train too (on the device reading), only outdoor areas never do.
        if not outdoor_available and area_id not in learning_disabled and not room_config.get("is_outdoor", False):
            learning_paused_reason: str | None = "outdoor_unavailable"
        else:
            learning_paused_reason = None

        room_data["live"] = {
            "current_temp": live.get("current_temp"),
            "current_humidity": live.get("current_humidity"),
            "target_temp": live.get("target_temp"),
            "heat_target": live.get("heat_target"),
            "cool_target": live.get("cool_target"),
            "mode": live.get("mode", "idle"),
            "heating_power": live.get("heating_power", 0),
            "device_setpoint": live.get("device_setpoint"),
            "window_open": live.get("window_open", False),
            "external_heat_active": live.get("external_heat_active", False),
            "external_heat_until": live.get("external_heat_until"),
            **build_override_live(
                room_config,
                suppressed=is_override_suppressed(room_config, settings, live.get("presence_away", False)),
            ),
            "active_schedule_index": live.get("active_schedule_index", -1),
            "confidence": live.get("confidence"),
            "mpc_active": live.get("mpc_active", False),
            "presence_away": live.get("presence_away", False),
            "occupancy_vacant": live.get("occupancy_vacant", False),
            "target_reason": live.get("target_reason", ""),
            "co2": live.get("co2"),
            "voc": live.get("voc"),
            "air_quality_bad": live.get("air_quality_bad", False),
            "air_quality_reason": live.get("air_quality_reason"),
            "ventilation_active": live.get("ventilation_active", False),
            "room_fan_active": live.get("room_fan_active", False),
            "ventilation_quiet": live.get("ventilation_quiet", False),
            "room_fan_quiet": live.get("room_fan_quiet", False),
            # Devices with a low or empty battery (#229), worst first
            "battery": live.get("battery", []),
            # Heats but does not get warm: Unix time of the detection, None without a fault
            "heating_fault_since": live.get("heating_fault_since"),
            # Devices that do not take commands, [{entity_id, name}]
            "unresponsive_devices": live.get("unresponsive_devices", []),
            "humidity_high": live.get("humidity_high", False),
            "humidity_low": live.get("humidity_low", False),
            "humidity_ventilate": live.get("humidity_ventilate", False),
            "humidity_vent_blocked": live.get("humidity_vent_blocked", False),
            "ac_dry_active": live.get("ac_dry_active", False),
            "humidifier_active": live.get("humidifier_active", False),
            # Sun sensor (#303): kind (irradiance/illuminance/percent) and learning/active/unavailable/unsupported
            "solar_sensor": live.get("solar_sensor"),
            "mold_risk_level": live.get("mold_risk_level", "ok"),
            "mold_surface_rh": live.get("mold_surface_rh"),
            "mold_surface_temp": live.get("mold_surface_temp"),
            "mold_prevention_active": live.get("mold_prevention_active", False),
            "mold_prevention_delta": live.get("mold_prevention_delta", 0),
            "overheat_hold_active": live.get("overheat_hold_active", False),
            "overheat_hold_until": live.get("overheat_hold_until"),
            "dehumidifier_active": live.get("dehumidifier_active", False),
            "dehumidifier_lower_bound": live.get("dehumidifier_lower_bound", 50),
            "dehumidifier_status": live.get("dehumidifier_status", "off"),
            "dehumidifier_runtime_today": live.get("dehumidifier_runtime_today", 0),
            "ventilation_recommended": live.get("ventilation_recommended", False),
            "ventilation_indoor_ah": live.get("ventilation_indoor_ah"),
            "ventilation_outdoor_ah": live.get("ventilation_outdoor_ah"),
            "n_observations": live.get("n_observations", 0),
            # A paused room does not fade the boost, so no countdown for it
            "boost_applied_at": None if area_id in learning_disabled else boost_anchors.get(area_id),
            "blind_position": live.get("blind_position"),
            "cover_auto_paused": live.get("cover_auto_paused", False),
            "cover_override_until": live.get("cover_override_until"),
            "cover_forced_reason": live.get("cover_forced_reason", ""),
            "cover_reason": live.get("cover_reason", ""),
            "active_cover_schedule_index": live.get("active_cover_schedule_index", -1),
            "active_heat_sources": live.get("active_heat_sources"),
            "heat_source_mode": live.get("heat_source_mode", "auto"),
            "heat_source_mode_origin": live.get("heat_source_mode_origin", "default"),
            "heat_source_override": (
                room_config.get("heat_source_override") if is_heat_source_override_active(room_config) else None
            ),
            "heat_source_override_until": (
                room_config.get("heat_source_override_until") if is_heat_source_override_active(room_config) else None
            ),
            "heat_source_schedule_index": live.get("heat_source_schedule_index", -1),
            "heat_source_next_change": live.get("heat_source_next_change"),
            "heat_source_waiting": live.get("heat_source_waiting", False),
            "heat_source_reason": live.get("heat_source_reason", ""),
            "heat_source_configuration_warning": live.get("heat_source_configuration_warning", ""),
            "heat_source_schedule_warnings": live.get("heat_source_schedule_warnings", []),
            "learning_paused_reason": learning_paused_reason,
            "heating_blocked_by_cooling": live.get("heating_blocked_by_cooling", False),
            "cooling_interlock_reason": live.get("cooling_interlock_reason"),
            "ac_tariff_status": live.get("ac_tariff_status"),
            "ac_heating_locked": live.get("ac_heating_locked", False),
            "ac_boost_target": live.get("ac_boost_target"),
            "ac_boost_until": live.get("ac_boost_until"),
            "shared_ac_waiting_reason": live.get("shared_ac_waiting_reason"),
            "compressor_protection_active": live.get("compressor_protection_active", False),
            "compressor_protection_reason": live.get("compressor_protection_reason"),
            "uniform_group_mode": live.get("uniform_group_mode"),
            "compressor_protection_until": live.get("compressor_protection_until"),
            "coil_dry_active": live.get("coil_dry_active", False),
            "coil_dry_phase": live.get("coil_dry_phase"),
            "coil_dry_until": live.get("coil_dry_until"),
            "coil_dry_entities": live.get("coil_dry_entities", []),
            "schedule_temp_warnings": live.get("schedule_temp_warnings", []),
            "price_level": live.get("price_level"),
            "preheat": live.get("preheat"),
            "setback": live.get("setback"),
            "outdoor_pause": live.get("outdoor_pause"),
            "price_shift_heat": live.get("price_shift_heat", 0.0),
            "price_shift_cool": live.get("price_shift_cool", 0.0),
            "recent_temps": coordinator.recent_temps.get(area_id) if coordinator else [],
        }
        result[area_id] = room_data

    # Vacation state from settings
    vacation_until = settings.get("vacation_until")
    vacation_active = bool(vacation_until and time.time() < vacation_until)

    connection.send_result(
        msg["id"],
        {
            "rooms": result,
            "rooms_without_area": [
                {"area_id": area_id, "display_name": room.get("display_name", area_id)}
                for area_id, room in rooms_without_area(hass, rooms).items()
            ],
            "reusable_schedules": [
                {"id": sid, "name": schedule["name"]} for sid, schedule in reusable_schedules.items()
            ],
            # Countdowns in the browser compare against this, not against the device's own clock
            "server_time": time.time(),
            "outdoor_temp": coordinator.outdoor_temp_effective if coordinator else None,
            # Devices serving several rooms: what they do, for whom, who holds them back (#276)
            "shared_devices": coordinator.shared_devices_live() if coordinator else [],
            "outdoor_humidity": coordinator.outdoor_humidity if coordinator else None,
            "vacation_active": vacation_active,
            "vacation_temp": settings.get("vacation_temp") if vacation_active else None,
            "vacation_until": vacation_until if vacation_active else None,
            "hidden_rooms": settings.get("hidden_rooms", []),
            "room_order": settings.get("room_order", []),
            "group_by_floor": settings.get("group_by_floor", False),
            "floor_order": settings.get("floor_order", []),
            "ha_floor_order": ha_floor_order(hass),
            "control_mode": settings.get("control_mode", DEFAULT_CONTROL_MODE),
            "climate_control_active": settings.get("climate_control_active", True),
            "presence_enabled": settings.get("presence_enabled", False),
            "price_entity": settings.get("price_entity", ""),
            "price_status": coordinator.price_status() if coordinator else None,
            "outdoor_heating_max": settings.get("outdoor_heating_max", DEFAULT_OUTDOOR_HEATING_MAX),
            "presence_persons": settings.get("presence_persons", []),
            "presence_away_action": settings.get("presence_away_action", "eco"),
            **_presence_override_fields(settings),
            "schedule_off_action": settings.get("schedule_off_action", "eco"),
            "anyone_home": _compute_anyone_home(hass, settings),
            "valve_protection_enabled": settings.get("valve_protection_enabled", False),
            "coil_dry_enabled": settings.get("coil_dry_enabled", False),
            "coil_dry_minutes": settings.get("coil_dry_minutes", DEFAULT_COIL_DRY_MINUTES),
            "coil_dry_mode": settings.get("coil_dry_mode", COIL_DRY_MODE_FAN_ONLY),
            "coil_dry_fan_mode": settings.get("coil_dry_fan_mode", DEFAULT_COIL_DRY_FAN_MODE),
            "coil_dry_min_cooling_minutes": settings.get(
                "coil_dry_min_cooling_minutes", DEFAULT_COIL_DRY_MIN_COOLING_MINUTES
            ),
            "coil_dry_drain_minutes": settings.get("coil_dry_drain_minutes", DEFAULT_COIL_DRY_DRAIN_MINUTES),
            "compressor_groups": settings.get("compressor_groups", []),
            "mold_detection_enabled": settings.get("mold_detection_enabled", False),
            "mold_prevention_enabled": settings.get("mold_prevention_enabled", False),
            "mold_prevention_intensity": settings.get("mold_prevention_intensity", "medium"),
            "fan_quiet_start": settings.get("fan_quiet_start", ""),
            "fan_quiet_end": settings.get("fan_quiet_end", ""),
        },
    )


# ---------------------------------------------------------------------------
# Save room (upsert: create or update)
# ---------------------------------------------------------------------------


_heat_run_limit = vol.Any(None, vol.All(vol.Coerce(int), vol.Range(min=0, max=HEAT_RUN_LIMIT_MAX_MINUTES)))

_DEVICE_SCHEMA = vol.Schema(
    vol.All(
        {
            vol.Required("entity_id"): str,
            vol.Required("type"): vol.In(["trv", "ac"]),
            vol.Optional("role", default="auto"): vol.In(["primary", "secondary", "auto"]),
            vol.Optional("heating_system_type", default=""): vol.In(["", "radiator", "underfloor"]),
            vol.Optional("idle_action", default="off"): vol.In(["off", "fan_only", "setback", "low"]),
            vol.Optional("idle_fan_mode", default="low"): str,
            # No default: devices without it keep their stored form (#255)
            vol.Optional("setback_auto_off"): bool,
            # No default: missing or None = 2 K, 0 K for a direct TRV with room sensor
            vol.Optional("setback_offset"): vol.Any(
                None, vol.All(vol.Coerce(float), vol.Range(min=SETBACK_OFFSET_MIN, max=SETBACK_OFFSET_MAX))
            ),
            vol.Optional("setpoint_mode", default="proportional"): vol.In(["proportional", "direct"]),
            vol.Optional("setpoint_offset", default=0.0): vol.All(
                vol.Coerce(float), vol.Range(min=SETPOINT_OFFSET_MIN, max=SETPOINT_OFFSET_MAX)
            ),
            # No default: missing or None = no own limit (#601)
            vol.Optional("max_boost"): vol.Any(
                None, vol.All(vol.Coerce(float), vol.Range(min=MAX_BOOST_MIN, max=MAX_BOOST_MAX))
            ),
            # No default: missing or None = automatic
            vol.Optional("min_run_minutes"): _heat_run_limit,
            vol.Optional("min_off_minutes"): _heat_run_limit,
            vol.Optional("coil_dry", default=COIL_DRY_INHERIT): vol.In(COIL_DRY_OVERRIDES),
            vol.Optional("coil_dry_minutes", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=60)),
            vol.Optional("coil_dry_mode", default=""): vol.In(["", *COIL_DRY_MODES]),
            vol.Optional("coil_dry_fan_mode", default=""): str,
            vol.Optional("energy_sensor"): vol.Any("", cv.entity_domain("sensor")),
            vol.Optional("valve_opening_entity"): _number_entity_or_empty,
            vol.Optional("valve_closing_entity"): _number_entity_or_empty,
            # No default: devices without it keep their stored form (#482)
            vol.Optional("valve_closing_mode"): vol.In(VALVE_CLOSING_MODES),
            # The TRV stays off while its valve is held (#537); no default, as above
            vol.Optional("valve_thermostat_off"): bool,
            # The fan alone evens out the rooms of a shared device; no default, as above
            vol.Optional("circulate"): bool,
            # An AC next to another heat source that never heats; no default, as above
            vol.Optional("cool_only"): bool,
            vol.Optional("damper_entities"): vol.All([_damper_entity], vol.Unique()),
            # Rooms that stay open while the shared device runs, in %; missing = the default
            vol.Optional("damper_min_open"): vol.Any(None, vol.All(vol.Coerce(int), vol.Range(min=0, max=100))),
        },
        _validate_device_idle_action,
        _validate_device_coil_dry,
        _validate_device_valve,
    )
)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/rooms/save",
        vol.Required("area_id"): str,
        vol.Optional("thermostats"): [str],
        vol.Optional("acs"): [str],
        vol.Optional("devices"): [_DEVICE_SCHEMA],
        vol.Optional("temperature_sensor"): str,
        vol.Optional("humidity_sensor"): str,
        vol.Optional("dehumidifier_enabled"): bool,
        vol.Optional("dehumidifier_lower_bound"): vol.All(vol.Coerce(float), vol.Range(min=1, max=99)),
        # Deprecated: older clients send it; it maps onto humidity_max and is never stored
        vol.Optional("dehumidifier_upper_bound"): vol.All(vol.Coerce(float), vol.Range(min=2, max=100)),
        vol.Optional("mold_prevention_heating"): bool,
        vol.Optional("ventilation_hint_enabled"): bool,
        vol.Optional("dehumidifier_tank_sensor"): vol.Any("", vol.Match(r"^binary_sensor\.[a-z0-9_]+$")),
        # None = the device's minimum, 0 = leave the device's own target alone
        vol.Optional("dehumidifier_device_target"): vol.Any(None, vol.All(vol.Coerce(int), vol.Range(min=0, max=100))),
        vol.Optional("dehumidifier_power_sensor"): vol.Any("", cv.entity_domain("sensor")),
        vol.Optional("dehumidifier_switch"): vol.Any("", cv.entity_domain("switch")),
        vol.Optional("preheat_max_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=720)),
        vol.Optional("occupancy_sensors"): [str],
        vol.Optional("occupancy_eco_enabled"): bool,
        vol.Optional("occupancy_eco_delay"): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_OCCUPANCY_ECO_DELAY_MINUTES, max=240)
        ),
        vol.Optional("preheat_enabled"): bool,
        vol.Optional("price_shift"): vol.All(vol.Coerce(float), vol.Range(min=0, max=MAX_PRICE_SHIFT_K)),
        vol.Optional("follow_device_setpoint"): bool,
        vol.Optional("climate_mode"): vol.In(CLIMATE_MODES),
        vol.Optional("cooling_interlock_entities"): [cv.entity_domain("climate")],
        vol.Optional("cooling_interlock_delay"): vol.All(vol.Coerce(int), vol.Range(min=0, max=3600)),
        vol.Optional("cooling_interlock_deadband"): vol.All(vol.Coerce(float), vol.Range(min=0, max=2)),
        vol.Optional("schedules"): [{vol.Required("entity_id"): str}],
        vol.Optional("schedule_selector_entity"): str,
        vol.Optional("roommind_schedule_id"): str,
        vol.Optional("external_heat_sensors"): [
            vol.All(str, vol.Match(rf"^({'|'.join(EXTERNAL_HEAT_DOMAINS)})\.[a-z0-9_]+$"))
        ],
        vol.Optional("external_heat_delta_on"): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=20)),
        vol.Optional("external_heat_delta_off"): vol.All(vol.Coerce(float), vol.Range(min=0, max=20)),
        vol.Optional("external_heat_power_threshold"): vol.All(vol.Coerce(float), vol.Range(min=0, max=10000)),
        vol.Optional("external_heat_cooldown"): vol.All(vol.Coerce(int), vol.Range(min=0, max=720)),
        vol.Optional("window_sensors"): [str],
        vol.Optional("window_open_delay"): vol.Coerce(int),
        vol.Optional("comfort_temp"): _TARGET_TEMP,
        vol.Optional("eco_temp"): _TARGET_TEMP,
        vol.Optional("comfort_heat"): _TARGET_TEMP,
        vol.Optional("comfort_cool"): _TARGET_TEMP,
        vol.Optional("eco_heat"): _TARGET_TEMP,
        vol.Optional("eco_cool"): _TARGET_TEMP,
        # Nobody home with presence_away_action "away"; None (or unset) = eco
        vol.Optional("away_heat"): vol.Any(None, _TARGET_TEMP),
        vol.Optional("away_cool"): vol.Any(None, _TARGET_TEMP),
        vol.Optional("presence_persons"): [str],
        vol.Optional("display_name"): str,
        vol.Optional("heating_system_type"): vol.In(["", "radiator", "underfloor"]),
        vol.Optional("covers"): [str],
        vol.Optional("covers_auto_enabled"): bool,
        vol.Optional("covers_deploy_threshold"): vol.All(vol.Coerce(float), vol.Range(min=0)),
        vol.Optional("covers_min_position"): vol.All(vol.Coerce(int), vol.Range(min=0, max=99)),
        vol.Optional("covers_outdoor_min_temp"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0, max=35))),
        vol.Optional("covers_override_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=480)),
        vol.Optional("cover_schedules"): [
            {
                vol.Required("entity_id"): str,
                vol.Optional("mode", default="force"): vol.In(["force", "gate"]),
            }
        ],
        vol.Optional("cover_schedule_selector_entity"): str,
        vol.Optional("cover_orientations"): {str: vol.All(vol.Coerce(int), vol.Range(min=0, max=359))},
        vol.Optional("covers_night_close"): bool,
        vol.Optional("covers_night_close_elevation"): vol.All(vol.Coerce(float), vol.Range(min=-18, max=10)),
        vol.Optional("covers_night_close_offset_minutes"): vol.All(vol.Coerce(int), vol.Range(min=-120, max=120)),
        vol.Optional("covers_night_position"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
        vol.Optional("covers_snap_deploy"): bool,
        vol.Optional("covers_window_hold"): bool,
        vol.Optional("cover_min_positions"): {str: vol.All(vol.Coerce(int), vol.Range(min=0, max=99))},
        vol.Optional("ignore_presence"): bool,
        vol.Optional("is_outdoor"): bool,
        vol.Optional("valve_protection_exclude"): [str],
        vol.Optional("heat_source_orchestration"): bool,
        vol.Optional("heat_source_primary_delta"): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=5.0)),
        vol.Optional("heat_source_outdoor_threshold"): vol.All(vol.Coerce(float), vol.Range(min=-20, max=25)),
        vol.Optional("heat_source_ac_min_outdoor"): vol.All(vol.Coerce(float), vol.Range(min=-30, max=40)),
        vol.Optional("heat_source_price_aware"): bool,
        vol.Optional("heat_source_schedules"): [{vol.Required("entity_id"): str}],
        vol.Optional("heat_source_schedule_selector_entity"): str,
        vol.Optional("climate_control_enabled"): bool,
        vol.Optional("learning_enabled"): bool,
        vol.Optional("ac_morning_boost"): bool,
        vol.Optional("co2_sensor"): str,
        vol.Optional("co2_threshold"): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_CO2_THRESHOLD, max=MAX_CO2_THRESHOLD)
        ),
        vol.Optional("voc_sensor"): str,
        vol.Optional("solar_sensor"): str,
        # In the sensor's own unit (index, ppb, µg/m³); None = the reading is shown, not judged
        vol.Optional("voc_threshold"): vol.Any(None, vol.All(vol.Coerce(float), vol.Range(min=0.001, max=1e6))),
        vol.Optional("ventilation_entity"): vol.Any(
            "", vol.All(str, vol.Match(rf"^({'|'.join(VENTILATION_DOMAINS)})\.[a-z0-9_]+$"))
        ),
        vol.Optional("humidity_max"): vol.Any(
            None, vol.All(vol.Coerce(float), vol.Range(min=MIN_HUMIDITY_MAX, max=MAX_HUMIDITY_MAX))
        ),
        vol.Optional("humidity_min"): vol.Any(
            None, vol.All(vol.Coerce(float), vol.Range(min=MIN_HUMIDITY_MIN, max=MAX_HUMIDITY_MIN))
        ),
        vol.Optional("dehumidifier_entity"): vol.Any(
            "", vol.All(str, vol.Match(rf"^({'|'.join(HUMIDITY_DEVICE_DOMAINS)})\.[a-z0-9_]+$"))
        ),
        vol.Optional("humidifier_entity"): vol.Any(
            "", vol.All(str, vol.Match(rf"^({'|'.join(HUMIDITY_DEVICE_DOMAINS)})\.[a-z0-9_]+$"))
        ),
        vol.Optional("room_fan_entity"): vol.Any(
            "", vol.All(str, vol.Match(rf"^({'|'.join(VENTILATION_DOMAINS)})\.[a-z0-9_]+$"))
        ),
        vol.Optional("room_fan_mode"): vol.In(ROOM_FAN_MODES),
        # Quiet hours per fan: on/off, the general times or the room's own ("HH:MM", "" not set)
        vol.Optional("ventilation_quiet_enabled"): bool,
        vol.Optional("ventilation_quiet_custom"): bool,
        vol.Optional("ventilation_quiet_start"): vol.Any("", vol.All(str, vol.Match(FAN_QUIET_TIME_PATTERN))),
        vol.Optional("ventilation_quiet_end"): vol.Any("", vol.All(str, vol.Match(FAN_QUIET_TIME_PATTERN))),
        vol.Optional("room_fan_quiet_enabled"): bool,
        vol.Optional("room_fan_quiet_custom"): bool,
        vol.Optional("room_fan_quiet_start"): vol.Any("", vol.All(str, vol.Match(FAN_QUIET_TIME_PATTERN))),
        vol.Optional("room_fan_quiet_end"): vol.Any("", vol.All(str, vol.Match(FAN_QUIET_TIME_PATTERN))),
        vol.Optional("ac_dry_enabled"): bool,
        vol.Optional("override_duration_mode"): vol.In(OVERRIDE_DURATION_MODES),
        vol.Optional("override_duration_minutes"): vol.All(
            vol.Coerce(int), vol.Range(min=MIN_OVERRIDE_DURATION_MINUTES, max=MAX_OVERRIDE_DURATION_MINUTES)
        ),
        vol.Optional("mold_enabled"): bool,
        vol.Optional("mold_prevention_intensity"): vol.In([None, "", "light", "medium", "strong"]),
    }
)
@websocket_api.async_response
async def websocket_save_room(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Create or update a room configuration."""
    store = get_store(hass)
    area_id = msg["area_id"]

    # Build config dict from optional fields present in the message
    config: dict = {}
    for key in _ROOM_SAVE_FIELDS:
        if key in msg:
            config[key] = msg[key]

    if "dehumidifier_upper_bound" in msg and "humidity_max" not in msg:
        config["humidity_max"] = msg["dehumidifier_upper_bound"]

    # Non-admins (dashboard card) may change targets, mode and control of an existing room only
    user = connection.user
    if (user is None or not user.is_admin) and (store.get_room(area_id) is None or set(config) - _USER_ROOM_FIELDS):
        _send_error(
            connection, msg["id"], websocket_api.ERR_UNAUTHORIZED, "admin_only", "Only administrators can change this"
        )
        return
    room_persons = config.get("presence_persons")
    if room_persons:
        # Only newly added persons are checked: the panel sends the whole list on every save,
        # so a room stored before this rule (repair issue) must stay saveable until fixed.
        stored_room = store.get_room(area_id) or {}
        already = set(stored_room.get("presence_persons") or [])
        global_persons = store.get_settings().get("presence_persons", [])
        foreign = [p for p in room_persons if p not in global_persons and p not in already]
        if foreign:
            _send_error(
                connection,
                msg["id"],
                "invalid",
                "presence_person_not_global",
                "Room persons must be selected in the global presence settings first: {entities}",
                entities=", ".join(foreign),
            )
            return
    if config.get("mold_prevention_intensity") == "":
        config["mold_prevention_intensity"] = None  # "" is the legacy spelling of inherit
    merged = {**(store.get_room(area_id) or {}), **config}
    # Only where the dehumidifier is in play: the stored default of 50 must not cap humidity_max of other rooms
    upper = effective(merged, {}, "dehumidifier_upper").value
    if (merged.get("dehumidifier_enabled") or "dehumidifier_lower_bound" in config) and merged.get(
        "dehumidifier_lower_bound", 50
    ) >= upper:
        _send_error(
            connection,
            msg["id"],
            "invalid",
            "dehumidifier_lower_not_below_upper",
            "The dehumidifier's switch-off bound must be below the room's upper humidity limit",
        )
        return
    if merged.get("dehumidifier_enabled") and (
        not merged.get("dehumidifier_entity") or not merged.get("humidity_sensor")
    ):
        _send_error(
            connection,
            msg["id"],
            "invalid_dehumidifier",
            "dehumidifier_incomplete",
            "Select a dehumidifier and humidity sensor first",
        )
        return

    entity = merged.get("dehumidifier_entity")
    if entity and any(
        other_id != area_id and other.get("dehumidifier_entity") == entity
        for other_id, other in store.get_rooms().items()
    ):
        _send_error(
            connection,
            msg["id"],
            "duplicate_entity",
            "dehumidifier_taken",
            "This dehumidifier is already assigned to another room",
        )
        return

    schedule_id = config.get("roommind_schedule_id")
    if schedule_id and schedule_id not in store.get_schedules():
        _send_error(
            connection, msg["id"], "invalid_schedule", "schedule_missing", "This reusable schedule no longer exists."
        )
        return
    if (room := await _async_apply_room_config(hass, connection, msg["id"], area_id, config)) is not None:
        connection.send_result(msg["id"], {"room": room})


async def _async_apply_room_config(
    hass: HomeAssistant, connection: ActiveConnection, msg_id: int, area_id: str, config: dict
) -> dict | None:
    """Check and store a room change; None after an error was sent."""
    rooms = await _async_apply_room_configs(hass, connection, msg_id, {area_id: config})
    return rooms[area_id] if rooms is not None else None


def _room_config_error(
    hass: HomeAssistant, area_id: str, config: dict, rooms: dict[str, dict]
) -> tuple[str, str | Exception] | None:
    """Why this change of a room cannot be stored, as ``(error code, message)``."""
    # Reject RoomMind's own entities to prevent self-assignment (#86)
    if err := _validate_no_own_entities(config, f"{DOMAIN}_"):
        return "invalid_entity", err
    if err := _validate_no_duplicate_devices(config):
        return "duplicate_entity", err
    merged = {**rooms.get(area_id, {}), **config}
    if humidity_err := _validate_humidity_control(hass, area_id, merged, config, rooms):
        return humidity_err
    return _validate_external_heat(merged)


async def _async_apply_room_configs(
    hass: HomeAssistant, connection: ActiveConnection, msg_id: int, changes: dict[str, dict]
) -> dict[str, dict] | None:
    """Check changes of several rooms, then store all of them; None after an error was sent."""
    store = get_store(hass)
    rooms = store.get_rooms()
    for area_id, config in changes.items():
        if err := _room_config_error(hass, area_id, config, rooms):
            code, detail = err
            if isinstance(detail, Exception):
                _send_validation_error(connection, msg_id, code, detail)
            else:
                connection.send_error(msg_id, code, detail)
            return None
        rooms[area_id] = {**rooms.get(area_id, {}), **config}
        if ("thermostats" in config or "acs" in config) and "devices" not in config:
            _LOGGER.warning(
                "Room save for '%s' uses legacy thermostats/acs fields without devices. "
                "This is deprecated and will be removed in a future version.",
                area_id,
            )

    before = {area_id: dict(store.get_room(area_id) or {}) for area_id in changes}
    saved: dict[str, dict] = await store.async_save_rooms(changes)
    coordinator = _get_coordinator(hass)
    for area_id, room in saved.items():
        await _async_release_dropped_valves(
            hass,
            area_id,
            get_valve_entities(before[area_id].get("devices", [])),
            get_valve_entities(room.get("devices", [])),
        )
    # Creates the entities of a new room and refreshes, once for all of them
    if coordinator:
        for area_id, room in saved.items():
            old_room = before[area_id]
            # A new reference sensor starts the room's thermal model over
            if old_room and room.get("temperature_sensor", "") != old_room.get("temperature_sensor", ""):
                coordinator.reset_thermal_room(area_id)
                await store.async_save_thermal_data(coordinator.model_manager.to_dict())
        await coordinator.async_room_added(*saved.values())
    async_check_presence_persons(hass)
    return saved


# ---------------------------------------------------------------------------
# One device in several rooms (#276)
# ---------------------------------------------------------------------------


_DEVICE_ROOM_SCHEMA = vol.Schema(
    {
        vol.Required("area_id"): str,
        # None takes the device out of the room
        vol.Required("device"): vol.Any(None, _DEVICE_SCHEMA),
        # Only for a room that has none yet
        vol.Optional("temperature_sensor", default=""): str,
        vol.Optional("valve_protection_exclude", default=False): bool,
    }
)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/devices/rooms",
        vol.Required("entity_id"): str,
        vol.Required("rooms"): vol.All([_DEVICE_ROOM_SCHEMA], vol.Length(min=1)),
    }
)
@websocket_api.async_response
async def websocket_device_rooms(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Put one device into rooms or take it out of them, all or nothing.

    Unlike rooms/save this leaves the rooms' other devices alone: the caller only knows them as of
    its last poll. The answer has what was taken out per room, in the form this command takes for
    an undo.
    """
    eid = msg["entity_id"]
    stored = get_store(hass).get_rooms()
    changes: dict[str, dict] = {}
    removed: list[dict] = []
    for entry in msg["rooms"]:
        area_id, device = entry["area_id"], entry["device"]
        if device is not None and device["entity_id"] != eid:
            connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "The device is another entity")
            return
        if area_id in changes:
            connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, "A room is listed twice")
            return
        room = stored.get(area_id, {})
        devices = room.get("devices", [])
        excluded = room.get("valve_protection_exclude", [])
        present = get_device_by_eid(devices, eid)
        sensor = entry["temperature_sensor"] if device and not room.get("temperature_sensor") else ""
        if (device is None) == (present is None):
            # Already there or gone, as after the same change in another tab
            if sensor:
                changes[area_id] = {"temperature_sensor": sensor}
            continue
        config: dict = {"devices": [d for d in devices if d.get("entity_id") != eid] + ([device] if device else [])}
        if eid in excluded or (device and entry["valve_protection_exclude"]):
            config["valve_protection_exclude"] = [e for e in excluded if e != eid] + (
                [eid] if device and entry["valve_protection_exclude"] else []
            )
        if sensor:
            config["temperature_sensor"] = sensor
        changes[area_id] = config
        if present is not None:
            removed.append(
                {
                    "area_id": area_id,
                    "device": present,
                    "valve_protection_exclude": eid in excluded,
                }
            )
    if changes and await _async_apply_room_configs(hass, connection, msg["id"], changes) is None:
        return
    connection.send_result(msg["id"], {"changed": list(changes), "removed": removed})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/devices/update",
        vol.Required("entity_id"): str,
        # The room whose entry changes; what belongs to the device goes to its other rooms too
        vol.Required("area_id"): str,
        # Fields of the device, None removes one
        vol.Optional("changes", default=dict): dict,
        # Kept per room, set here for every room that has the device
        vol.Optional("valve_protection_exclude"): bool,
    }
)
@websocket_api.async_response
async def websocket_update_device(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Change fields of a device a room has, merged into what is stored now."""
    eid, area_id = msg["entity_id"], msg["area_id"]
    stored = get_store(hass).get_rooms()
    present = get_device_by_eid(stored.get(area_id, {}).get("devices", []), eid)
    if present is None:
        connection.send_error(msg["id"], "not_found", f"Room '{area_id}' does not have '{eid}'")
        return
    changes: dict[str, dict] = {}
    if msg["changes"]:
        # Written to every room, also where an older release left the rooms with different settings
        for other_id, room in {area_id: stored[area_id], **stored}.items():
            devices = room.get("devices", [])
            if (entry := get_device_by_eid(devices, eid)) is None:
                continue
            change = {k: v for k, v in msg["changes"].items() if other_id == area_id or k not in ROOM_DEVICE_KEYS}
            if not change:
                continue
            # One device has one type, what else is allowed depends on it
            merged = {**entry, "type": present.get("type"), **change, "entity_id": eid}
            merged = {k: v for k, v in merged.items() if v is not None}
            try:
                device = _DEVICE_SCHEMA(merged)
            except vol.Invalid as err:
                connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
                return
            changes[other_id] = {"devices": [device if d.get("entity_id") == eid else d for d in devices]}
    if (exclude := msg.get("valve_protection_exclude")) is not None:
        for other_id, room in stored.items():
            excluded = room.get("valve_protection_exclude", [])
            if get_device_by_eid(room.get("devices", []), eid) and (eid in excluded) != exclude:
                changes.setdefault(other_id, {})["valve_protection_exclude"] = [e for e in excluded if e != eid] + (
                    [eid] if exclude else []
                )
    if changes and await _async_apply_room_configs(hass, connection, msg["id"], changes) is None:
        return
    connection.send_result(msg["id"], {"success": True})


async def _async_release_dropped_valves(
    hass: HomeAssistant,
    area_id: str,
    old: dict[str, ValveEntities],
    new: dict[str, ValveEntities],
    *,
    hand_back: bool = True,
) -> None:
    """Hand valves RoomMind no longer controls back to their TRVs (#413).

    Nobody else would: without the config RoomMind does not know these number
    entities any more, and the valve would stay pinned where it was last set.
    """
    for climate_eid, valve in old.items():
        updated = new.get(climate_eid)
        if updated and (updated.opening, updated.closing) == (valve.opening, valve.closing):
            # A closing-mode change is applied by the next control cycle, not
            # by releasing with the old idle semantics during config save.
            continue
        try:
            await async_release_valve(
                hass,
                climate_eid,
                valve.opening,
                valve.closing,
                area_id=area_id,
                hand_back=hand_back,
                idle_opening=valve.idle_opening,
                once=True,
            )
        except Exception:  # a device's integration may raise anything from its service
            _LOGGER.warning("Room '%s': releasing the valve of '%s' failed", area_id, climate_eid, exc_info=True)


# ---------------------------------------------------------------------------
# Delete room
# ---------------------------------------------------------------------------


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/rooms/delete",
        vol.Required("area_id"): str,
    }
)
@websocket_api.async_response
async def websocket_delete_room(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Delete a room."""
    store = get_store(hass)
    area_id = msg["area_id"]

    old_room = dict(store.get_room(area_id) or {})
    old_valves = get_valve_entities(old_room.get("devices", []))
    try:
        await store.async_delete_room(area_id)
    except KeyError:
        _send_error(connection, msg["id"], "not_found", "room_not_found", "Room '{area_id}' not found", area_id=area_id)
        return

    await _async_release_dropped_valves(hass, area_id, old_valves, {})

    # Notify coordinator to remove sensor entities for the deleted room
    coordinator = _get_coordinator(hass)
    if coordinator:
        await coordinator.async_room_removed(area_id)
    # Persist the model removal immediately so stale learned state cannot return
    # on the next thermal-data save.
    await store.async_clear_thermal_data_room(area_id)
    await _async_forget_in_room_lists(store, area_id)
    await _async_drop_boost_anchors(store, [area_id])

    connection.send_result(msg["id"], {"success": True})


async def _async_drop_boost_anchors(store: RoomMindStore, area_ids: list[str] | None = None) -> None:
    """Forget the boost anchor with the model it counted on (None = every room)."""
    anchors = store.get_settings().get("boost_applied_at", {})
    if not anchors:
        return
    kept = {} if area_ids is None else {a: n for a, n in anchors.items() if a not in area_ids}
    if kept != anchors:
        await store.async_save_settings({"boost_applied_at": kept})


async def _async_forget_in_room_lists(store: RoomMindStore, area_id: str) -> None:
    """Drop a deleted room from the settings lists, else a new room in the same area inherits them."""
    settings = store.get_settings()
    changes = {
        key: [a for a in settings[key] if a != area_id]
        for key in ("hidden_rooms", "room_order")
        if area_id in (settings.get(key) or [])
    }
    if changes:
        await store.async_save_settings(changes)


async def async_remove_room(hass: HomeAssistant, area_id: str) -> bool:
    """Remove a room and its learned state, returning false when absent."""
    store = get_store(hass)
    room = store.get_room(area_id)
    if room is None:
        return False
    coordinator = _get_coordinator(hass)
    switched_off = bool(coordinator and coordinator.note_room_deleted(area_id, room))
    await store.async_delete_room(area_id)

    # The room target as setpoint would let a TRV that is switched off next cycle heat on by itself
    await _async_release_dropped_valves(
        hass, area_id, get_valve_entities(room.get("devices", [])), {}, hand_back=not switched_off
    )
    await _async_forget_in_room_lists(store, area_id)

    if coordinator:
        await coordinator.async_room_removed(area_id)
    await store.async_clear_thermal_data_room(area_id)
    await _async_drop_boost_anchors(store, [area_id])
    return True


async def async_pause_room(hass: HomeAssistant, area_id: str) -> None:
    """Stop a room whose area was deleted while preserving its configuration."""
    coordinator = _get_coordinator(hass)
    if get_store(hass).get_room(area_id) is not None and coordinator:
        await coordinator.async_room_paused(area_id)


async def async_resume_room(hass: HomeAssistant, area_id: str) -> None:
    """Resume a resting room when its area returns."""
    store = get_store(hass)
    room = store.get_room(area_id)
    if room is None:
        return
    await store.async_update_room(area_id, {REST_SWITCHED_OFF: False})
    coordinator = _get_coordinator(hass)
    resumed = store.get_room(area_id)
    if coordinator and resumed is not None:
        await coordinator.async_room_added(resumed)
