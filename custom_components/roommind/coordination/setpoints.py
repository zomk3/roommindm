"""Device setpoints: what each device is sent and adopting a setpoint changed on the device."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

from ..const import (
    AC_COOLING_BOOST_TARGET,
    AC_HEATING_BOOST_TARGET,
    CLIMATE_MODE_COOL_ONLY,
    CLIMATE_MODE_HEAT_ONLY,
    HEATING_BOOST_TARGET,
    MODE_COOLING,
    MODE_HEATING,
    OVERRIDE_CUSTOM,
)
from ..managers.ac_dry_manager import AcDryManager
from ..managers.device_setpoint_tracker import DeviceSetpointTracker
from ..managers.heat_source_orchestrator import HeatSourcePlan
from ..store import get_store
from ..utils.device_utils import (
    get_setpoint_offset,
)
from ..utils.schedule_utils import (
    band_in_force,
    override_until_for_room,
    set_band_sides,
)
from ..utils.temp_utils import ha_temp_to_celsius, ha_temp_unit_str

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


def _setpoint_side(attr: str, state: Any, device_type: str, climate_mode: str) -> str | None:
    """Which side of the room band a device setpoint stands for: "heat", "cool" or None if unclear."""
    if attr == "target_temp_low":
        return "heat"
    if attr == "target_temp_high":
        return "cool"
    if device_type == "trv" or state.state == "heat":
        return "heat"
    if state.state in ("cool", "dry"):
        return "cool"
    action = state.attributes.get("hvac_action")
    if state.state in ("heat_cool", "auto") and action in ("heating", "preheating"):
        return "heat"
    if state.state in ("heat_cool", "auto") and action == "cooling":
        return "cool"
    if climate_mode == CLIMATE_MODE_HEAT_ONLY:
        return "heat"
    if climate_mode == CLIMATE_MODE_COOL_ONLY:
        return "cool"
    return None


def _within_boost_cap(setpoint: float, cap: float | None, floor: float, hi: float | None = None) -> float:
    """A displayed heating setpoint trimmed like the sent one: to the device's cap, never below *floor* (#507).

    A *floor* at or above max_temp (*hi*) still gets the cap, the send does too (``below_max_temp``, #544).
    """
    if cap is None:
        return setpoint
    setpoint = min(setpoint, max(cap, floor))
    return cap if hi is not None and setpoint >= hi else setpoint


def _within_device_range(setpoint: float, lo: float | None, hi: float | None, cap: float | None = None) -> float:
    """A displayed direct setpoint (target + offset) within the device's min_temp/max_temp, as sent.

    At or above max_temp the send gets the device's boost cap (``below_max_temp``, #544).
    """
    if hi is not None and setpoint >= hi:
        setpoint = cap if cap is not None else hi
    if lo is not None:
        setpoint = max(setpoint, lo)
    return setpoint


class DeviceSetpointsMixin:
    """Device setpoints: what each device is sent and adopting a setpoint changed on the device. Part of RoomMindCoordinator."""

    _ac_dry: AcDryManager
    clear_override_seed: Any
    data: Any
    device_setpoints: DeviceSetpointTracker
    hass: HomeAssistant

    async def _async_adopt_device_setpoints(self, room: dict, settings: dict) -> dict:
        """Take a setpoint changed on a device over as the room target until the schedule changes next (#259).

        The value set on the device becomes the target, as with the room climate
        entity; a direct setpoint offset comes off again. Every device is observed,
        so its last setpoint is current when the room opts in. Returns the room
        with the override applied.
        """
        area_id = room.get("area_id", "unknown")
        climate_mode = room.get("climate_mode", "auto")
        devices = room.get("devices", [])
        full_control = bool(room.get("temperature_sensor"))
        # side -> (size of the change, new target °C); the biggest change wins
        chosen: dict[str, tuple[float, float]] = {}
        changed_on: list[str] = []
        for device in devices:
            eid = device.get("entity_id", "")
            state = self.hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown"):
                self.device_setpoints.forget_readings(eid)
                continue
            changes = self.device_setpoints.observe(
                eid,
                state.state,
                state.attributes,
                *self._setpoint_tolerances(state),
                narrower_range=device.get("type") == "ac",
            )
            if state.state == "dry" and self._ac_dry.is_running(eid):
                # RoomMind's dry runs to its stop point: the remote moves how far it dries, not the room band
                continue
            offset = get_setpoint_offset(devices, eid) if full_control else 0.0
            for attr, (before, after) in changes.items():
                side = _setpoint_side(attr, state, device.get("type", ""), climate_mode)
                if side is None:
                    continue
                size = abs(after - before)
                if size > chosen.get(side, (0.0, 0.0))[0]:
                    chosen[side] = (size, ha_temp_to_celsius(self.hass, after) - offset)
                changed_on.append(eid)
        if not changed_on or not room.get("follow_device_setpoint", False):
            return room
        if not (settings.get("climate_control_active", True) and room.get("climate_control_enabled", True)):
            return room
        live = ((self.data or {}).get("rooms") or {}).get(area_id) or {}
        heat, cool = (chosen[side][1] if side in chosen else None for side in ("heat", "cool"))
        band = set_band_sides(band_in_force(room, live), heat, cool, climate_mode)
        if band is None:
            return room
        override = {
            "override_heat": band[0],
            "override_cool": band[1],
            "override_until": override_until_for_room(self.hass, room),
            "override_type": OVERRIDE_CUSTOM,
        }
        _LOGGER.info(
            "Room '%s': setpoint changed on %s, holding %s/%s for the room's override duration",
            area_id,
            ", ".join(sorted(set(changed_on))),
            band[0],
            band[1],
        )
        await get_store(self.hass).async_update_room(area_id, override)
        self.clear_override_seed(area_id)
        return {**room, **override}

    def _setpoint_tolerances(self, state: Any) -> tuple[float, float]:
        """Smallest setpoint change that counts, and how far a device may round a sent value.

        Half the device's step for both. Without a known step a full default step
        (0.5 °C, 1 °F) for the rounding: RoomMind then sends unrounded values.
        """
        step = state.attributes.get("target_temp_step")
        try:
            step = float(step) if step is not None else None
        except (TypeError, ValueError):
            step = None
        if step and step > 0:
            return step / 2, step / 2
        default = 1.0 if ha_temp_unit_str(self.hass) == "°F" else 0.5
        return default / 2, default

    @staticmethod
    def _compute_device_setpoint_orchestrated(
        heat_source_plan: HeatSourcePlan,
        current_temp: float | None,
        target_temp: float | None,
        device_max_temp: float | None,
        ac_device_max_temp: float | None,
        direct_eids: set[str] | None = None,
        direct_offsets: dict[str, float] | None = None,
        direct_target: float | None = None,
        head_offsets: dict[str, float] | None = None,
        boost_caps: tuple[float | None, float | None] = (None, None),
    ) -> float | None:
        """Compute device setpoint from the orchestrated heat source plan.

        ``head_offsets`` are the learned heating offsets of proportional ACs; an AC's value
        is shown in its own frame, as async_apply() sends it. ``boost_caps`` (TRV, AC) are
        the highest heating setpoints the devices get (``boost_cap_ha``, °C).
        """
        if current_temp is None or target_temp is None:
            return None
        # Find the most representative active command
        active_cmds = [c for c in heat_source_plan.commands if c.active]
        if not active_cmds:
            return None
        # Pick the first active command (primary preferred, then secondary)
        cmd = active_cmds[0]
        if direct_eids and cmd.entity_id in direct_eids:
            base = direct_target if direct_target is not None else target_temp
            sp = base + (direct_offsets or {}).get(cmd.entity_id, 0.0)
            if cmd.device_type == "thermostat":
                return _within_device_range(sp, None, device_max_temp, boost_caps[0])
            return _within_device_range(sp, None, ac_device_max_temp, boost_caps[1])
        if cmd.device_type == "thermostat":
            boost = device_max_temp if device_max_temp is not None else HEATING_BOOST_TARGET
            cap = boost_caps[0]
        else:
            boost = ac_device_max_temp if ac_device_max_temp is not None else AC_HEATING_BOOST_TARGET
            cap = boost_caps[1]
        sp = round(current_temp + cmd.power_fraction * (boost - current_temp), 1)
        sp = max(target_temp, sp)
        sp = min(boost, sp)
        shift = 0.0
        if cmd.device_type == "ac" and head_offsets:
            shift = head_offsets.get(cmd.entity_id, 0.0)
            sp = min(boost, round(sp + shift, 1))
        return _within_boost_cap(sp, cap, target_temp + shift, boost)

    @staticmethod
    def _compute_device_setpoint(
        mode: str,
        power_fraction: float,
        current_temp: float | None,
        target_temp: float | None,
        has_external_sensor: bool,
        device_max_temp: float | None = None,
        device_min_temp: float | None = None,
        has_thermostats: bool = True,
        ac_device_max_temp: float | None = None,
        has_acs: bool = False,
        all_direct: bool = False,
        direct_offset: float = 0.0,
        direct_target: float | None = None,
        head_offset: float = 0.0,
        boost_caps: tuple[float | None, float | None] = (None, None),
    ) -> float | None:
        """Compute the device setpoint for UI display (Full Control only).

        ``head_offset`` is the learned AC sensor offset; it moves an AC-only room's value
        into the device's frame, as async_apply() sends it. ``boost_caps`` (TRV, AC) are the
        highest heating setpoints the devices get (``boost_cap_ha``, °C).
        """
        if not has_external_sensor or current_temp is None or target_temp is None:
            return None
        if all_direct:
            sp = (direct_target if direct_target is not None else target_temp) + direct_offset
            # As _call() clamps it: TRV range while a TRV room heats, else the AC range
            if has_thermostats and mode != MODE_COOLING:
                return _within_device_range(sp, None, device_max_temp, boost_caps[0])
            return _within_device_range(sp, device_min_temp, ac_device_max_temp, boost_caps[1])

        if mode == MODE_HEATING:
            # A room with TRVs shows the TRV setpoint, else the AC heating one (as async_apply sends it, #507)
            if has_thermostats:
                boost = device_max_temp if device_max_temp is not None else HEATING_BOOST_TARGET
            else:
                boost = ac_device_max_temp if ac_device_max_temp is not None else AC_HEATING_BOOST_TARGET
            if not has_thermostats and not has_acs:
                return None
            sp = round(current_temp + power_fraction * (boost - current_temp), 1)
            sp = max(target_temp, sp)
            sp = min(boost, sp)
            if has_thermostats:
                return _within_boost_cap(sp, boost_caps[0], target_temp, boost)
            sp = min(boost, round(sp + head_offset, 1))
            return _within_boost_cap(sp, boost_caps[1], target_temp + head_offset, boost)

        if mode == MODE_COOLING and has_acs:
            boost = device_min_temp if device_min_temp is not None else AC_COOLING_BOOST_TARGET
            sp = round(current_temp - power_fraction * (current_temp - boost), 1)
            sp = max(boost, sp)
            sp = min(target_temp, sp)
            return max(boost, round(sp + head_offset, 1))

        return None
