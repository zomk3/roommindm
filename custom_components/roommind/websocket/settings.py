"""Websocket commands for the global settings."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from ..const import (
    CONFLICT_RESOLUTIONS,
    CONTROL_MODE_BANGBANG,
    CONTROL_MODE_MPC,
    DEFAULT_COMPRESSOR_MIN_OFF_MINUTES,
    DEFAULT_COMPRESSOR_MIN_RUN_MINUTES,
    DEFAULT_CONFLICT_RESOLUTION,
    DEFAULT_OVERHEAT_HOLD_S,
    DOMAIN,
    FAN_QUIET_TIME_PATTERN,
    MASTER_ENTITY_DOMAINS,
    MASTER_OFF_MODE_OFF,
    MASTER_OFF_MODES,
    MASTER_OPTION_DEFAULTS,
    MASTER_SETPOINT_FIXED,
    MASTER_SETPOINT_SOURCES,
    MAX_MASTER_DELAY_S,
    MAX_MASTER_TEMPERATURE,
    MAX_OVERHEAT_HOLD_S,
    MIN_MASTER_TEMPERATURE,
    MIN_OVERHEAT_HOLD_S,
    PRESENCE_OVERRIDE_END,
    PRESENCE_OVERRIDE_MODES,
    PRESENCE_OVERRIDE_PAUSE,
    presence_override_from_legacy,
    presence_override_mode,
)
from ..repairs import async_check_presence_persons
from ..store import get_store
from ..utils.device_utils import (
    COIL_DRY_MODES,
)
from .common import _get_coordinator, _send_error

if TYPE_CHECKING:
    from homeassistant.components.websocket_api import ActiveConnection


_LOGGER = logging.getLogger(__name__)


_SETTINGS_SAVE_FIELDS = (
    "heat_pump_power_sensor",
    "heat_pump_active_watts",
    "outdoor_temp_sensor",
    "flow_temp_sensor",
    "price_entity",
    "outdoor_humidity_sensor",
    "outdoor_cooling_min",
    "outdoor_heating_max",
    "window_close_delay",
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
    "battery_notify_enabled",
    "mold_notification_targets",
    "mold_prevention_enabled",
    "mold_prevention_intensity",
    "mold_prevention_notify_enabled",
    "mold_prevention_notify_targets",
    "fan_quiet_start",
    "fan_quiet_end",
    "room_order",
    "group_by_floor",
    "floor_order",
    "compressor_groups",
)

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


def _is_roommind_entity(hass: HomeAssistant, entity_id: str) -> bool:
    """Whether RoomMind registered the entity; by name prefix only when the registry does not know it."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry is not None:
        return bool(entry.platform == DOMAIN)
    return entity_id.partition(".")[2].startswith("roommind_")


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "roommind/settings/save",
        vol.Optional("heat_pump_power_sensor"): vol.Any("", cv.entity_domain("sensor")),
        vol.Optional("heat_pump_active_watts"): vol.All(vol.Coerce(float), vol.Range(min=10, max=10000)),
        vol.Optional("outdoor_temp_sensor"): str,
        vol.Optional("flow_temp_sensor"): str,
        vol.Optional("price_entity"): str,
        vol.Optional("outdoor_humidity_sensor"): str,
        vol.Optional("outdoor_cooling_min"): vol.Coerce(float),
        vol.Optional("outdoor_heating_max"): vol.Coerce(float),
        vol.Optional("window_close_delay"): vol.All(vol.Coerce(int), vol.Range(min=0)),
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
        vol.Optional("battery_notify_enabled"): bool,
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
        # General fan quiet hours, for rooms that switch them on without times of their own
        vol.Optional("fan_quiet_start"): vol.Any("", vol.All(str, vol.Match(FAN_QUIET_TIME_PATTERN))),
        vol.Optional("fan_quiet_end"): vol.Any("", vol.All(str, vol.Match(FAN_QUIET_TIME_PATTERN))),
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
                vol.Optional("setpoint_source", default=MASTER_SETPOINT_FIXED): vol.In(MASTER_SETPOINT_SOURCES),
                vol.Optional("on_temperature", default=None): vol.Any(
                    None,
                    vol.All(vol.Coerce(float), vol.Range(min=MIN_MASTER_TEMPERATURE, max=MAX_MASTER_TEMPERATURE)),
                ),
                vol.Optional("off_temperature", default=None): vol.Any(
                    None,
                    vol.All(vol.Coerce(float), vol.Range(min=MIN_MASTER_TEMPERATURE, max=MAX_MASTER_TEMPERATURE)),
                ),
                vol.Optional("off_mode", default=MASTER_OFF_MODE_OFF): vol.In(MASTER_OFF_MODES),
                vol.Optional("overheat_protection", default=False): bool,
                vol.Optional("overheat_hold_seconds", default=DEFAULT_OVERHEAT_HOLD_S): vol.All(
                    vol.Coerce(int), vol.Range(min=MIN_OVERHEAT_HOLD_S, max=MAX_OVERHEAT_HOLD_S)
                ),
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
                domain = master.partition(".")[0]
                # RoomMind's own entities (e.g. its climate control switch) would switch RoomMind itself
                if domain not in MASTER_ENTITY_DOMAINS or _is_roommind_entity(hass, master):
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
