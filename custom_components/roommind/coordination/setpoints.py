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
    DOMAIN,
    HEATING_BOOST_TARGET,
    MODE_COOLING,
    MODE_HEATING,
    OVERRIDE_CUSTOM,
    OVERRIDE_OFF,
    is_override_active,
    is_override_off,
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
from ..utils.temp_utils import celsius_to_ha_temp, ha_temp_to_celsius, ha_temp_unit_str
from .overrides import _OVERRIDE_CLEARED
from .shared import _changed_age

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
        """Take a change made on a device over until the schedule changes next (#259, #637).

        The setpoint set on the device becomes the target, as with the room climate
        entity; a direct setpoint offset comes off again. An AC switched off on the
        device holds the room off once nothing else in it runs (a radiator that still
        heats keeps the room on); a device switched on again ends that. Every device
        is observed, so its last state is current when the room opts in. Returns the
        room with the override applied.
        """
        area_id = room.get("area_id", "unknown")
        climate_mode = room.get("climate_mode", "auto")
        devices = room.get("devices", [])
        full_control = bool(room.get("temperature_sensor"))
        # side -> (size of the change, new target °C); the biggest change wins
        chosen: dict[str, tuple[float, float]] = {}
        changed_on: list[str] = []
        switched_off: list[str] = []
        switched_on: list[str] = []
        running = False
        for device in devices:
            eid = device.get("entity_id", "")
            state = self.hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown"):
                self.device_setpoints.forget_readings(eid)
                continue
            switch = self.device_setpoints.observe_mode(eid, state.state, _changed_age(state))
            if switch == "off" and device.get("type") == "ac":
                switched_off.append(eid)
            elif switch == "on":
                switched_on.append(eid)
            running = running or state.state != "off"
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
                    taken = self._offset_taken(room, state, side, before, offset, self._setpoint_tolerances(state)[0])
                    chosen[side] = (size, ha_temp_to_celsius(self.hass, after) - taken)
                changed_on.append(eid)
        if not (changed_on or switched_off or switched_on) or not room.get("follow_device_setpoint", False):
            return room
        if not (settings.get("climate_control_active", True) and room.get("climate_control_enabled", True)):
            return room
        store = self.hass.data[DOMAIN]["store"]
        held_off = is_override_active(room) and is_override_off(room)
        if switched_off and not running and not held_off:
            # Off wins over a setpoint the device reports with it
            override = {
                "override_heat": None,
                "override_cool": None,
                "override_until": override_until_for_room(self.hass, room),
                "override_type": OVERRIDE_OFF,
            }
            _LOGGER.info(
                "Room '%s': switched off on %s, holding the room off for the room's override duration",
                area_id,
                ", ".join(sorted(switched_off)),
            )
            await store.async_update_room(area_id, override)
            self.clear_override_seed(area_id)
            return {**room, **override}
        if held_off and switched_on and not changed_on:
            _LOGGER.info("Room '%s': switched on on %s, the room follows its schedule again", area_id, switched_on[0])
            await store.async_update_room(area_id, dict(_OVERRIDE_CLEARED))
            self.clear_override_seed(area_id)
            return {**room, **_OVERRIDE_CLEARED}
        if not changed_on:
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

    def _offset_taken(self, room: dict, state: Any, side: str, before: float, offset: float, tolerance: float) -> float:
        """The offset (°C) that was in effect on the setpoint *before* the turn (#543).

        A send the device clamped at its max_temp (min_temp for a negative offset) carried
        less of the offset than configured; the turn counts from what the device showed.
        """
        if not offset:
            return offset
        live = ((self.data or {}).get("rooms") or {}).get(room.get("area_id", "unknown")) or {}
        band = band_in_force(room, live)
        target = band[0] if side == "heat" else band[1]
        limit = state.attributes.get("max_temp" if offset > 0 else "min_temp")
        try:
            limit = float(limit) if limit is not None else None
        except (TypeError, ValueError):
            limit = None
        if target is None or limit is None:
            return offset
        wanted = celsius_to_ha_temp(self.hass, target + offset)
        sign = 1 if offset > 0 else -1
        # One step of margin, as the boost cap sits a step below max_temp; a wanted value beyond the shown one
        # separates a clamp from a send that simply was this value
        if sign * (limit - before) > 2 * tolerance + 0.01 or sign * (wanted - before) <= tolerance:
            return offset
        shown = ha_temp_to_celsius(self.hass, before) - target
        return max(0.0, min(offset, shown)) if offset > 0 else min(0.0, max(offset, shown))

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
        ac_boosts: dict[str, float] | None = None,
    ) -> float | None:
        """Compute device setpoint from the orchestrated heat source plan.

        ``head_offsets`` are the learned heating offsets of proportional ACs; an AC's value
        is shown in its own frame, as async_apply() sends it. ``boost_caps`` (TRV, AC) are
        the highest heating setpoints the devices get (``boost_cap_ha``, °C). ``ac_boosts``
        is how far past the target each proportional AC may be set (slider, ``max_boost``).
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
        if cmd.device_type == "ac" and ac_boosts and cmd.entity_id in ac_boosts:
            sp = min(sp, target_temp + ac_boosts[cmd.entity_id])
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
        ac_boost: float | None = None,
    ) -> float | None:
        """Compute the device setpoint for UI display (Full Control only).

        ``head_offset`` is the learned AC sensor offset; it moves an AC-only room's value
        into the device's frame, as async_apply() sends it. ``boost_caps`` (TRV, AC) are the
        highest heating setpoints the devices get (``boost_cap_ha``, °C). ``ac_boost`` is how
        far past the target the room's proportional ACs may be set (slider, ``max_boost``).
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
            if ac_boost is not None:
                sp = min(sp, target_temp + ac_boost)
            sp = min(boost, round(sp + head_offset, 1))
            return _within_boost_cap(sp, boost_caps[1], target_temp + head_offset, boost)

        if mode == MODE_COOLING and has_acs:
            boost = device_min_temp if device_min_temp is not None else AC_COOLING_BOOST_TARGET
            sp = round(current_temp - power_fraction * (current_temp - boost), 1)
            sp = max(boost, sp)
            sp = min(target_temp, sp)
            if ac_boost is not None:
                sp = max(sp, target_temp - ac_boost)
            return max(boost, round(sp + head_offset, 1))

        return None
