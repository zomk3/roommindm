"""WebSocket API for RoomMind room CRUD operations."""

from __future__ import annotations

import logging
import time
import uuid
from functools import partial
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv

from .const import (
    CLIMATE_MODES,
    CONFLICT_RESOLUTIONS,
    CONTROL_MODE_BANGBANG,
    CONTROL_MODE_MPC,
    DEFAULT_COMPRESSOR_MIN_OFF_MINUTES,
    DEFAULT_COMPRESSOR_MIN_RUN_MINUTES,
    DEFAULT_CONFLICT_RESOLUTION,
    DEFAULT_CONTROL_MODE,
    DOMAIN,
    HUMIDITY_DEVICE_DOMAINS,
    HUMIDITY_LIMIT_GAP,
    MASTER_ENTITY_DOMAINS,
    MASTER_OFF_MODE_OFF,
    MASTER_OFF_MODES,
    MASTER_OPTION_DEFAULTS,
    MAX_CO2_THRESHOLD,
    MAX_HUMIDITY_MAX,
    MAX_HUMIDITY_MIN,
    MAX_MASTER_DELAY_S,
    MAX_MASTER_TEMPERATURE,
    MAX_OVERRIDE_DURATION_MINUTES,
    MAX_PRICE_SHIFT_K,
    MAX_TARGET_TEMP,
    MIN_CO2_THRESHOLD,
    MIN_HUMIDITY_MAX,
    MIN_HUMIDITY_MIN,
    MIN_MASTER_TEMPERATURE,
    MIN_OCCUPANCY_ECO_DELAY_MINUTES,
    MIN_OVERRIDE_DURATION_MINUTES,
    MIN_TARGET_TEMP,
    OVERRIDE_CUSTOM,
    OVERRIDE_DURATION_MODES,
    OVERRIDE_ENDS,
    OVERRIDE_TYPES,
    PRESENCE_OVERRIDE_END,
    PRESENCE_OVERRIDE_MODES,
    PRESENCE_OVERRIDE_PAUSE,
    ROOM_FAN_MODES,
    VENTILATION_DOMAINS,
    build_override_live,
    is_override_suppressed,
    presence_override_from_legacy,
    presence_override_mode,
)
from .control.direct_valve import async_release_valve
from .errors import RoomMindValidationError
from .repairs import async_check_presence_persons
from .services.analytics_service import (
    _compute_target_forecast,  # noqa: F401 - re-exported for tests
    _csv_to_points,  # noqa: F401 - re-exported for tests
    _safe_float,  # noqa: F401 - re-exported for tests
    build_analytics_data,
)
from .store import get_store
from .utils.area_utils import REST_SWITCHED_OFF, ha_floor_order, rooms_without_area
from .utils.device_utils import (
    COIL_DRY_INHERIT,
    COIL_DRY_MODE_FAN_ONLY,
    COIL_DRY_MODES,
    COIL_DRY_ON,
    COIL_DRY_OVERRIDES,
    DEFAULT_COIL_DRY_DRAIN_MINUTES,
    DEFAULT_COIL_DRY_FAN_MODE,
    DEFAULT_COIL_DRY_MIN_COOLING_MINUTES,
    DEFAULT_COIL_DRY_MINUTES,
    SETPOINT_OFFSET_MAX,
    SETPOINT_OFFSET_MIN,
    VALVE_CLOSING_MODES,
    ValveEntities,
    get_valve_entities,
)
from .utils.reusable_schedule import import_helper_blocks, schedule_summary, validate_schedule
from .utils.schedule_utils import (
    mask_override_band,
    override_hold_until,
    override_preset_band,
    override_until_for_room,
    room_has_schedule,
)
from .utils.settings_resolver import effective, effective_all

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


if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection

    from .coordinator import RoomMindCoordinator
    from .store import RoomMindStore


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
    "window_close_delay",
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
    "is_outdoor",
    "heat_source_orchestration",
    "heat_source_primary_delta",
    "heat_source_outdoor_threshold",
    "heat_source_ac_min_outdoor",
    "heat_source_price_aware",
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
    "ac_dry_enabled",
    "override_duration_mode",
    "override_duration_minutes",
    "mold_enabled",
    "mold_prevention_intensity",
)

# Same limits as the room climate entity; also turns away nan/inf
_TARGET_TEMP = vol.All(vol.Coerce(float), vol.Range(min=MIN_TARGET_TEMP, max=MAX_TARGET_TEMP))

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

_SETTINGS_SAVE_FIELDS = (
    "heat_pump_power_sensor",
    "heat_pump_active_watts",
    "outdoor_temp_sensor",
    "price_entity",
    "outdoor_humidity_sensor",
    "outdoor_cooling_min",
    "outdoor_heating_max",
    "control_mode",
    "comfort_weight",
    "weather_entity",
    "outdoor_unavailable_notify",
    "climate_control_active",
    "learning_disabled_rooms",
    "hidden_rooms",
    "vacation_temp",
    "vacation_until",
    "prediction_enabled",
    "presence_enabled",
    "presence_persons",
    "presence_away_action",
    "presence_override",
    "schedule_off_action",
    "ac_tariff_enabled",
    "ac_off_peak_start",
    "ac_off_peak_end",
    "ac_morning_boost_enabled",
    "ac_morning_boost_minutes",
    "ac_morning_boost_stop_margin",
    "ac_morning_boost_rooms",
    "valve_protection_enabled",
    "valve_protection_interval_days",
    "coil_dry_enabled",
    "coil_dry_minutes",
    "coil_dry_mode",
    "coil_dry_fan_mode",
    "coil_dry_min_cooling_minutes",
    "coil_dry_drain_minutes",
    "mold_detection_enabled",
    "mold_humidity_threshold",
    "mold_f_rsi",
    "mold_sustained_minutes",
    "dehumidifier_delay_minutes",
    "dehumidifier_min_on_minutes",
    "dehumidifier_min_off_minutes",
    "dehumidifier_quiet_enabled",
    "dehumidifier_quiet_start",
    "dehumidifier_quiet_end",
    "dehumidifier_ventilation_notify",
    "dehumidifier_prefer_ventilation",
    "mold_notification_cooldown",
    "mold_notifications_enabled",
    "mold_notification_targets",
    "mold_prevention_enabled",
    "mold_prevention_intensity",
    "mold_prevention_notify_enabled",
    "mold_prevention_notify_targets",
    "room_order",
    "group_by_floor",
    "floor_order",
    "compressor_groups",
)


# _safe_float, _csv_to_points and _compute_target_forecast are imported from
# .services.analytics_service (see imports above) and re-exported so that
# existing callers (incl. tests) keep working.


def _compute_anyone_home(hass: HomeAssistant, settings: dict) -> bool:
    """Return True if at least one tracked person is home (or fail-safe)."""
    from .utils.presence_utils import is_presence_away

    return not is_presence_away(hass, {}, settings)  # all away


def _own_entity_error(entity_id: str) -> RoomMindValidationError:
    return RoomMindValidationError(
        "own_entity", "Cannot assign RoomMind's own entity '{entity_id}' to a room", entity_id=entity_id
    )


def _validate_no_own_entities(config: dict, own_prefix: str) -> RoomMindValidationError | None:
    """Check that no RoomMind-owned entities are assigned. Returns the error or None."""
    for field in ("thermostats", "acs", "window_sensors", "covers", "occupancy_sensors"):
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
    for field, wrong_class in _HUMIDITY_DEVICE_FIELDS.items():
        eid = changed.get(field) or ""
        state = hass.states.get(eid) if eid.startswith("humidifier.") else None
        if state is not None and state.attributes.get("device_class") == wrong_class:
            return "invalid_entity", f"'{eid}' is a {wrong_class}"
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
            **build_override_live(
                room_config,
                suppressed=is_override_suppressed(room_config, settings, live.get("presence_away", False)),
            ),
            "active_schedule_index": live.get("active_schedule_index", -1),
            "confidence": live.get("confidence"),
            "mpc_active": live.get("mpc_active", False),
            "presence_away": live.get("presence_away", False),
            "occupancy_vacant": live.get("occupancy_vacant", False),
            "co2": live.get("co2"),
            "voc": live.get("voc"),
            "air_quality_bad": live.get("air_quality_bad", False),
            "air_quality_reason": live.get("air_quality_reason"),
            "ventilation_active": live.get("ventilation_active", False),
            "room_fan_active": live.get("room_fan_active", False),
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
        },
    )


# ---------------------------------------------------------------------------
# Save room (upsert: create or update)
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/rooms/save",
        vol.Required("area_id"): str,
        vol.Optional("thermostats"): [str],
        vol.Optional("acs"): [str],
        vol.Optional("devices"): [
            vol.All(
                {
                    vol.Required("entity_id"): str,
                    vol.Required("type"): vol.In(["trv", "ac"]),
                    vol.Optional("role", default="auto"): vol.In(["primary", "secondary", "auto"]),
                    vol.Optional("heating_system_type", default=""): vol.In(["", "radiator", "underfloor"]),
                    vol.Optional("idle_action", default="off"): vol.In(["off", "fan_only", "setback", "low"]),
                    vol.Optional("idle_fan_mode", default="low"): str,
                    vol.Optional("setback_auto_off"): bool,
                    vol.Optional("setpoint_mode", default="proportional"): vol.In(["proportional", "direct"]),
                    vol.Optional("setpoint_offset", default=0.0): vol.All(
                        vol.Coerce(float), vol.Range(min=SETPOINT_OFFSET_MIN, max=SETPOINT_OFFSET_MAX)
                    ),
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
                },
                _validate_device_idle_action,
                _validate_device_coil_dry,
                _validate_device_valve,
            )
        ],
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
        vol.Optional("window_sensors"): [str],
        vol.Optional("window_open_delay"): vol.Coerce(int),
        vol.Optional("window_close_delay"): vol.Coerce(int),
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
        vol.Optional("heat_source_ac_min_outdoor"): vol.All(vol.Coerce(float), vol.Range(min=-30, max=5)),
        vol.Optional("heat_source_price_aware"): bool,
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

    # Reject RoomMind's own entities to prevent self-assignment (#86)
    own_prefix = f"{DOMAIN}_"
    err = _validate_no_own_entities(config, own_prefix)
    if err:
        _send_validation_error(connection, msg["id"], "invalid_entity", err)
        return
    # Reject duplicate entity_ids in devices[]
    err = _validate_no_duplicate_devices(config)
    if err:
        _send_validation_error(connection, msg["id"], "duplicate_entity", err)
        return
    schedule_id = config.get("roommind_schedule_id")
    if schedule_id and schedule_id not in store.get_schedules():
        _send_error(
            connection, msg["id"], "invalid_schedule", "schedule_missing", "This reusable schedule no longer exists."
        )
        return
    humidity_err = _validate_humidity_control(
        hass, area_id, {**(store.get_room(area_id) or {}), **config}, config, store.get_rooms()
    )
    if humidity_err:
        connection.send_error(msg["id"], *humidity_err)
        return

    if ("thermostats" in config or "acs" in config) and "devices" not in config:
        _LOGGER.warning(
            "Room save for '%s' uses legacy thermostats/acs fields without devices. "
            "This is deprecated and will be removed in a future version.",
            area_id,
        )

    old_room = dict(store.get_room(area_id) or {})
    old_valves = get_valve_entities(old_room.get("devices", []))
    room = await store.async_save_room(area_id, config)
    new_valves = get_valve_entities(room.get("devices", []))
    await _async_release_dropped_valves(hass, area_id, old_valves, new_valves)

    # Notify coordinator to create/update sensor entities for the room
    coordinator = _get_coordinator(hass)
    if coordinator:
        reference_changed = old_room and room.get("temperature_sensor", "") != old_room.get("temperature_sensor", "")
        if reference_changed:
            coordinator.reset_thermal_room(area_id)
            await store.async_save_thermal_data(coordinator.model_manager.to_dict())
        await coordinator.async_room_added(room)

    async_check_presence_persons(hass)
    connection.send_result(msg["id"], {"room": room})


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
            )
        except Exception:  # noqa: BLE001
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
# Get settings
# ---------------------------------------------------------------------------


def _presence_override_fields(settings: dict) -> dict:
    """``presence_override`` plus the two retired booleans derived from it."""
    mode = presence_override_mode(settings)
    return {
        "presence_override": mode,
        # Compatibility output for the dashboard card bundle and older frontends, derived from presence_override.
        "presence_clears_override": mode == PRESENCE_OVERRIDE_PAUSE,
        "presence_ends_override": mode == PRESENCE_OVERRIDE_END,
    }


@websocket_api.websocket_command({vol.Required("type"): "roommind/settings/get"})
@websocket_api.async_response
async def websocket_get_settings(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Return global settings."""
    store = get_store(hass)
    settings = store.get_settings()
    connection.send_result(
        msg["id"], {"settings": {**settings, **_presence_override_fields(settings), **store.legacy_room_lists()}}
    )


# ---------------------------------------------------------------------------
# Save settings
# ---------------------------------------------------------------------------


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/settings/save",
        vol.Optional("heat_pump_power_sensor"): vol.Any("", cv.entity_domain("sensor")),
        vol.Optional("heat_pump_active_watts"): vol.All(vol.Coerce(float), vol.Range(min=10, max=10000)),
        vol.Optional("outdoor_temp_sensor"): str,
        vol.Optional("price_entity"): str,
        vol.Optional("outdoor_humidity_sensor"): str,
        vol.Optional("outdoor_cooling_min"): vol.Coerce(float),
        vol.Optional("outdoor_heating_max"): vol.Coerce(float),
        vol.Optional("control_mode"): vol.In([CONTROL_MODE_MPC, CONTROL_MODE_BANGBANG]),
        vol.Optional("comfort_weight"): vol.Coerce(float),
        vol.Optional("weather_entity"): str,
        vol.Optional("outdoor_unavailable_notify"): bool,
        vol.Optional("climate_control_active"): bool,
        vol.Optional("learning_disabled_rooms"): [str],
        vol.Optional("hidden_rooms"): [str],
        vol.Optional("prediction_enabled"): bool,
        vol.Optional("vacation_temp"): vol.Coerce(float),
        vol.Optional("vacation_until"): vol.Any(vol.Coerce(float), None),
        vol.Optional("presence_enabled"): bool,
        vol.Optional("presence_persons"): [str],
        vol.Optional("presence_away_action"): vol.In(["eco", "off", "away"]),
        vol.Optional("presence_override"): vol.In(PRESENCE_OVERRIDE_MODES),
        # Retired booleans: older clients still send them, they map to presence_override and are never stored.
        vol.Optional("presence_clears_override"): bool,
        vol.Optional("ac_tariff_enabled"): bool,
        vol.Optional("ac_off_peak_start"): vol.Match(r"^(?:[01]\d|2[0-3]):[0-5]\d$"),
        vol.Optional("ac_off_peak_end"): vol.Match(r"^(?:[01]\d|2[0-3]):[0-5]\d$"),
        vol.Optional("ac_morning_boost_enabled"): bool,
        vol.Optional("ac_morning_boost_minutes"): vol.All(vol.Coerce(int), vol.Range(min=5, max=120)),
        vol.Optional("ac_morning_boost_stop_margin"): vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
        # Deprecated: accepted from older clients so they do not fail validation, then ignored and not stored.
        vol.Optional("ac_morning_boost_offset"): vol.All(vol.Coerce(float), vol.Range(min=0, max=5)),
        vol.Optional("ac_morning_boost_rooms"): [str],
        vol.Optional("presence_ends_override"): bool,
        vol.Optional("schedule_off_action"): vol.In(["eco", "off"]),
        vol.Optional("valve_protection_enabled"): bool,
        vol.Optional("valve_protection_interval_days"): vol.All(vol.Coerce(int), vol.Range(min=1, max=90)),
        vol.Optional("coil_dry_enabled"): bool,
        vol.Optional("coil_dry_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=60)),
        vol.Optional("coil_dry_mode"): vol.In(COIL_DRY_MODES),
        vol.Optional("coil_dry_fan_mode"): str,
        vol.Optional("coil_dry_min_cooling_minutes"): vol.All(vol.Coerce(int), vol.Range(min=1, max=240)),
        vol.Optional("coil_dry_drain_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=15)),
        vol.Optional("mold_detection_enabled"): bool,
        vol.Optional("mold_humidity_threshold"): vol.All(vol.Coerce(float), vol.Range(min=50, max=90)),
        vol.Optional("mold_f_rsi"): vol.All(vol.Coerce(float), vol.Range(min=0.6, max=0.95)),
        vol.Optional("mold_sustained_minutes"): vol.All(vol.Coerce(int), vol.Range(min=5, max=120)),
        vol.Optional("dehumidifier_delay_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=120)),
        vol.Optional("dehumidifier_min_on_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=60)),
        vol.Optional("dehumidifier_min_off_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=60)),
        vol.Optional("dehumidifier_quiet_enabled"): bool,
        vol.Optional("dehumidifier_quiet_start"): vol.Match(r"^([01]\d|2[0-3]):[0-5]\d$"),
        vol.Optional("dehumidifier_quiet_end"): vol.Match(r"^([01]\d|2[0-3]):[0-5]\d$"),
        vol.Optional("dehumidifier_ventilation_notify"): bool,
        vol.Optional("dehumidifier_prefer_ventilation"): bool,
        vol.Optional("mold_notification_cooldown"): vol.All(vol.Coerce(int), vol.Range(min=10, max=1440)),
        vol.Optional("mold_notifications_enabled"): bool,
        vol.Optional("mold_notification_targets"): [
            {
                vol.Required("entity_id"): str,
                vol.Optional("person_entity", default=""): str,
                vol.Optional("notify_when", default="always"): vol.In(["always", "home_only"]),
            }
        ],
        vol.Optional("mold_prevention_enabled"): bool,
        vol.Optional("mold_prevention_intensity"): vol.In(["light", "medium", "strong"]),
        vol.Optional("mold_prevention_notify_enabled"): bool,
        vol.Optional("mold_prevention_notify_targets"): [
            {
                vol.Required("entity_id"): str,
                vol.Optional("person_entity", default=""): str,
                vol.Optional("notify_when", default="always"): vol.In(["always", "home_only"]),
            }
        ],
        vol.Optional("room_order"): [str],
        vol.Optional("group_by_floor"): bool,
        vol.Optional("floor_order"): [str],
        vol.Optional("compressor_groups"): [
            {
                vol.Required("id"): str,
                vol.Required("name"): str,
                vol.Required("members"): vol.All([str], vol.Length(min=1)),
                vol.Optional("min_run_minutes", default=DEFAULT_COMPRESSOR_MIN_RUN_MINUTES): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=60)
                ),
                vol.Optional("min_off_minutes", default=DEFAULT_COMPRESSOR_MIN_OFF_MINUTES): vol.All(
                    vol.Coerce(int), vol.Range(min=1, max=30)
                ),
                vol.Optional("master_entity", default=""): str,
                vol.Optional("conflict_resolution", default=DEFAULT_CONFLICT_RESOLUTION): vol.In(CONFLICT_RESOLUTIONS),
                vol.Optional("action_script", default=""): str,
                vol.Optional("enforce_uniform_mode", default=False): bool,
                vol.Optional("shared_ac_control", default=False): bool,
                vol.Optional("night_cooling_members", default=[]): [str],
                vol.Optional("heating_idle_mode", default="off"): vol.In(["off", "minimum_heat"]),
                vol.Optional("min_rooms", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=50)),
                vol.Optional("start_delay_seconds", default=0): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=MAX_MASTER_DELAY_S)
                ),
                vol.Optional("run_on_seconds", default=0): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=MAX_MASTER_DELAY_S)
                ),
                vol.Optional("on_temperature", default=None): vol.Any(
                    None,
                    vol.All(vol.Coerce(float), vol.Range(min=MIN_MASTER_TEMPERATURE, max=MAX_MASTER_TEMPERATURE)),
                ),
                vol.Optional("off_temperature", default=None): vol.Any(
                    None,
                    vol.All(vol.Coerce(float), vol.Range(min=MIN_MASTER_TEMPERATURE, max=MAX_MASTER_TEMPERATURE)),
                ),
                vol.Optional("off_mode", default=MASTER_OFF_MODE_OFF): vol.In(MASTER_OFF_MODES),
            }
        ],
    }
)
@websocket_api.async_response
async def websocket_save_settings(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Save global settings (partial merge)."""
    store = get_store(hass)
    changes: dict = {}
    for key in _SETTINGS_SAVE_FIELDS:
        if key in msg:
            changes[key] = msg[key]

    legacy_sent = {k: msg[k] for k in ("presence_clears_override", "presence_ends_override") if k in msg}
    if legacy_sent and "presence_override" not in msg:
        current = presence_override_mode(store.get_settings())
        changes["presence_override"] = presence_override_from_legacy(
            {
                "presence_clears_override": current == PRESENCE_OVERRIDE_PAUSE,
                "presence_ends_override": current == PRESENCE_OVERRIDE_END,
                **legacy_sent,
            }
        )

    effective = {**store.get_settings(), **changes}
    if effective.get("ac_off_peak_start", "00:00") == effective.get("ac_off_peak_end", "05:00"):
        _send_error(connection, msg["id"], "invalid_tariff", "tariff_same_times", "Off-peak start and end must differ.")
        return
    for area_id in changes.get("ac_morning_boost_rooms", []):
        room = store.get_room(area_id)
        if (
            room is None
            or room.get("is_outdoor")
            or not room.get("temperature_sensor")
            or room.get("climate_mode") == "cool_only"
            or not any(d.get("type") == "ac" for d in room.get("devices", []))
        ):
            _send_error(
                connection,
                msg["id"],
                "invalid_tariff",
                "morning_boost_room",
                "Morning boost needs a configured indoor AC room with an external temperature sensor.",
            )
            return

    # Validate compressor groups
    groups = changes.get("compressor_groups")
    if groups:
        group_ids = [g.get("id", "") for g in groups]
        if len(group_ids) != len(set(group_ids)):
            _send_error(
                connection, msg["id"], "duplicate_group_id", "group_id_duplicate", "Compressor group IDs must be unique"
            )
            return
        all_members: list[str] = []
        for g in groups:
            for eid in g.get("members", []):
                if not eid.startswith("climate."):
                    _send_error(
                        connection,
                        msg["id"],
                        "invalid_member",
                        "group_member_not_climate",
                        "Compressor group member '{entity_id}' is not a climate entity",
                        entity_id=eid,
                    )
                    return
            all_members.extend(g.get("members", []))
        if len(all_members) != len(set(all_members)):
            _send_error(
                connection,
                msg["id"],
                "duplicate_member",
                "group_member_duplicate",
                "A climate entity cannot be in multiple compressor groups",
            )
            return

        for group in groups:
            if group.get("shared_ac_control") and (
                group.get("master_entity") or group.get("action_script") or group.get("enforce_uniform_mode")
            ):
                _send_error(
                    connection,
                    msg["id"],
                    "shared_ac_conflict",
                    "shared_ac_conflict",
                    "Shared AC control replaces master/uniform-mode control",
                )
                return
            if not set(group.get("night_cooling_members", [])) <= set(group["members"]):
                _send_error(
                    connection,
                    msg["id"],
                    "invalid_night_member",
                    "night_member_outside_group",
                    "Night priority units must belong to their group",
                )
                return

        # Validate master_entity and action_script fields
        all_masters: list[str] = []
        for g in groups:
            master = g.get("master_entity", "")
            if master:
                domain, _, object_id = master.partition(".")
                # RoomMind's own entities (e.g. its climate control switch) would switch RoomMind itself
                if domain not in MASTER_ENTITY_DOMAINS or object_id.startswith("roommind_"):
                    _send_error(
                        connection,
                        msg["id"],
                        "invalid_master_entity",
                        "master_not_climate",
                        "Master entity '{entity_id}' must be a climate, switch or input_boolean entity",
                        entity_id=master,
                    )
                    return
                if master in g.get("members", []):
                    _send_error(
                        connection,
                        msg["id"],
                        "master_in_members",
                        "master_in_members",
                        "Master entity '{entity_id}' cannot also be a group member",
                        entity_id=master,
                    )
                    return
                if master in all_members:
                    _send_error(
                        connection,
                        msg["id"],
                        "master_is_other_member",
                        "master_in_other_group",
                        "Master entity '{entity_id}' is a member of another group",
                        entity_id=master,
                    )
                    return
                all_masters.append(master)
            script = g.get("action_script", "")
            if script and not script.startswith("script."):
                _send_error(
                    connection,
                    msg["id"],
                    "invalid_action_script",
                    "action_script_invalid",
                    "Action script '{entity_id}' must be a script entity",
                    entity_id=script,
                )
                return
        if len(all_masters) != len(set(all_masters)):
            _send_error(
                connection,
                msg["id"],
                "duplicate_master",
                "master_duplicate",
                "A master entity cannot be assigned to multiple groups",
            )
            return
        changes["compressor_groups"] = [
            {k: v for k, v in g.items() if k not in MASTER_OPTION_DEFAULTS or v != MASTER_OPTION_DEFAULTS[k]}
            for g in groups
        ]

    settings = await store.async_save_settings(changes)
    async_check_presence_persons(hass)
    connection.send_result(msg["id"], {"settings": {**settings, **store.legacy_room_lists()}})
    coordinator = _get_coordinator(hass)
    if "climate_control_active" in changes and coordinator:
        # Stop or resume control now, which also updates switch.roommind_climate_control (#291).
        await coordinator.async_request_refresh()


# ---------------------------------------------------------------------------
# Target temperature forecast (for analytics chart)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Get analytics data
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/analytics/get",
        vol.Required("area_id"): str,
        vol.Optional("range"): vol.In(["12h", "24h", "2d", "7d", "14d", "30d", "90d"]),
        vol.Optional("start_ts"): vol.Coerce(float),
        vol.Optional("end_ts"): vol.Coerce(float),
    }
)
@websocket_api.async_response
async def websocket_get_analytics(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Return analytics data for a room."""
    store = get_store(hass)
    if store.get_room(msg["area_id"]) is None:
        _send_error(
            connection, msg["id"], "not_found", "room_not_found", "Room '{area_id}' not found", area_id=msg["area_id"]
        )
        return
    coordinator = _get_coordinator(hass)
    result = await build_analytics_data(
        hass,
        msg["area_id"],
        msg.get("range", "12h"),
        store,
        coordinator,
        custom_start=msg.get("start_ts"),
        custom_end=msg.get("end_ts"),
    )
    connection.send_result(msg["id"], result)


# ---------------------------------------------------------------------------
# Reset thermal model (per room)
# ---------------------------------------------------------------------------


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/thermal/reset",
        vol.Required("area_id"): str,
    }
)
@websocket_api.async_response
async def websocket_thermal_reset(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Reset thermal model and history for a single room."""
    store = get_store(hass)
    area_id = msg["area_id"]
    if store.get_room(area_id) is None:
        _send_error(connection, msg["id"], "not_found", "room_not_found", "Room '{area_id}' not found", area_id=area_id)
        return
    coordinator = _get_coordinator(hass)

    # Clear learned model and residual heat tracking
    if coordinator:
        coordinator.reset_thermal_room(area_id)

    # Clear persisted thermal data
    await store.async_clear_thermal_data_room(area_id)
    await _async_drop_boost_anchors(store, [area_id])

    # Clear history CSV files
    if coordinator and coordinator.history_store:
        await hass.async_add_executor_job(coordinator.history_store.remove_room, area_id)

    connection.send_result(msg["id"], {"success": True})


# ---------------------------------------------------------------------------
# Reset thermal model (all rooms)
# ---------------------------------------------------------------------------


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "roommind/thermal/reset_all"})
@websocket_api.async_response
async def websocket_thermal_reset_all(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Reset thermal model and history for all rooms."""
    store = get_store(hass)
    coordinator = _get_coordinator(hass)

    # Clear all learned models — replace entire manager for clean state
    room_ids: list[str] = []
    if coordinator:
        room_ids = coordinator.reset_thermal_all()

    # Clear persisted thermal data
    await store.async_clear_all_thermal_data()
    await _async_drop_boost_anchors(store)

    # Clear history CSV files for all rooms, also those without a model (outdoor areas)
    if coordinator and coordinator.history_store:
        for area_id in sorted(set(room_ids) | set(store.get_rooms())):
            await hass.async_add_executor_job(coordinator.history_store.remove_room, area_id)

    connection.send_result(msg["id"], {"success": True})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/model/boost_learning",
        vol.Required("area_id"): str,
    }
)
@websocket_api.async_response
async def websocket_boost_learning(
    hass: HomeAssistant,
    connection: ActiveConnection,
    msg: dict,
) -> None:
    """Boost EKF covariance for a room to accelerate re-learning."""
    store = get_store(hass)
    coordinator = _get_coordinator(hass)
    area_id = msg["area_id"]

    if not coordinator:
        _send_error(connection, msg["id"], "no_coordinator", "coordinator_not_ready", "Coordinator not ready")
        return

    n_obs = coordinator.boost_learning(area_id)
    if n_obs is None:
        _send_error(connection, msg["id"], "no_model", "no_model", "Room has no learned model yet")
        return

    # The frontend counts the fade from this anchor
    settings = store.get_settings()
    boost_applied = dict(settings.get("boost_applied_at", {}))
    boost_applied[area_id] = n_obs
    await store.async_save_settings({"boost_applied_at": boost_applied})

    connection.send_result(msg["id"], {"success": True, "n_observations": n_obs})


# ---------------------------------------------------------------------------
# Diagnostics
# ---------------------------------------------------------------------------


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "roommind/diagnostics/get"})
@websocket_api.async_response
async def websocket_get_diagnostics(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Return full integration diagnostics via WebSocket."""
    from .diagnostics import async_get_config_entry_diagnostics

    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        _send_error(connection, msg["id"], "not_found", "no_config_entry", "No config entry found")
        return
    result = await async_get_config_entry_diagnostics(hass, entries[0])
    connection.send_result(msg["id"], result)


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
    from .utils.schedule_utils import read_schedule_blocks
    from .utils.temp_utils import ha_temp_to_celsius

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


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register all RoomMind WebSocket commands."""
    websocket_api.async_register_command(hass, websocket_import_schedule)
    websocket_api.async_register_command(hass, websocket_list_schedules)
    websocket_api.async_register_command(hass, websocket_save_schedule)
    websocket_api.async_register_command(hass, websocket_delete_schedule)
    websocket_api.async_register_command(hass, websocket_list_rooms)
    websocket_api.async_register_command(hass, websocket_save_room)
    websocket_api.async_register_command(hass, websocket_delete_room)
    websocket_api.async_register_command(hass, websocket_override_set)
    websocket_api.async_register_command(hass, websocket_override_clear)
    websocket_api.async_register_command(hass, websocket_get_settings)
    websocket_api.async_register_command(hass, websocket_save_settings)
    websocket_api.async_register_command(hass, websocket_get_analytics)
    websocket_api.async_register_command(hass, websocket_thermal_reset)
    websocket_api.async_register_command(hass, websocket_thermal_reset_all)
    websocket_api.async_register_command(hass, websocket_boost_learning)
    websocket_api.async_register_command(hass, websocket_get_diagnostics)
    websocket_api.async_register_command(hass, websocket_covers_clear_override)
