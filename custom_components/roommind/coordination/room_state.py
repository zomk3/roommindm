"""The live state of a room as the panel, entities and diagnostics read it."""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant

from ..const import (
    MODE_COOLING,
    MODE_HEATING,
    MODE_IDLE,
    TargetTemps,
    build_override_live,
    is_override_suppressed,
)
from ..control.mpc_controller import (
    acs_not_heating,
)
from ..control.thermal_model import RoomModelManager
from ..managers.ac_coil_dry_manager import CoilDryRoomResult
from ..managers.battery_manager import BatteryManager
from ..managers.cover_orchestrator import CoverOrchestrator, CoverResult
from ..managers.dehumidifier_manager import DehumidifierManager
from ..managers.external_heat_manager import ExternalHeatManager
from ..managers.head_offset_tracker import HeadOffsetTracker
from ..managers.heat_source_orchestrator import HeatSourcePlan
from ..managers.price_manager import PriceManager
from ..managers.recent_temps import RECENT_WINDOW_S, RecentTemps
from ..utils.device_utils import (
    get_ac_eids,
    get_all_entity_ids,
    get_direct_setpoint_eids,
    get_setpoint_offsets,
    get_trv_eids,
)
from ..utils.history_store import HistoryStore
from ..utils.sensor_utils import read_sensor_value
from ..utils.temp_utils import ha_temp_to_celsius
from .shared import _ac_boost_limits, _get_area_name, _heating_max

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


class RoomStateMixin:
    """The live state of a room as the panel, entities and diagnostics read it. Part of RoomMindCoordinator."""

    external_heat_manager: ExternalHeatManager
    _compute_device_setpoint: Any
    _compute_device_setpoint_orchestrated: Any
    _cover_orchestrator: CoverOrchestrator
    _dehumidifier_manager: DehumidifierManager
    _get_active_schedule_index: Any
    _batteries: BatteryManager
    _price_manager: PriceManager
    hass: HomeAssistant
    head_offsets: HeadOffsetTracker
    heat_source_states: dict[str, str]
    history_store: HistoryStore | None
    model_manager: RoomModelManager
    recent_temps: RecentTemps

    def _build_room_state_dict(
        self,
        *,
        area_id: str,
        room: dict,
        settings: dict,
        current_temp: float | None,
        current_temp_raw: float | None,
        current_humidity: float | None,
        target_temp: float | None,
        direct_target: float | None = None,
        preheat: dict[str, Any] | None = None,
        setback: dict[str, Any] | None = None,
        targets: TargetTemps,
        schedule_temp_warnings: list[dict[str, Any]],
        display_mode: str,
        display_pf: float,
        heat_source_plan: HeatSourcePlan | None,
        device_max_temp: float | None,
        ac_device_max_temp: float | None,
        device_min_temp: float | None,
        has_external_sensor: bool,
        boost_caps: tuple[float | None, float | None] = (None, None),
        window_open: bool,
        presence_away: bool,
        occupancy_vacant: bool,
        force_off: bool,
        external_heat_active: bool,
        mode: str,
        power_fraction: float,
        mold_risk_level: str | None,
        mold_surface_rh: float | None,
        mold_surface_temp: float | None,
        mold_prevention_active_room: bool,
        mold_prevention_temp_delta: float,
        shading_factor: float | None,
        overheat_hold: tuple[bool, float | None] = (False, None),
        target_reason: str = "",
        mold_boost: float = 0.0,
        price_shift: tuple[float, float] = (0.0, 0.0),
        q_occupancy: float,
        cover_eids: list[str],
        q_residual: float = 0.0,
        cover_result: CoverResult,
        mpc_active: bool,
        compressor_protection_reason: str | None = None,
        compressor_protection_until: float | None = None,
        coil_dry: CoilDryRoomResult | None = None,
        heat_source_live: dict[str, Any] | None = None,
        household_state: dict[str, Any] | None = None,
    ) -> dict:
        """Build the final room state dictionary."""
        _room_devices = room.get("devices", [])
        _direct_eids = get_direct_setpoint_eids(_room_devices)
        # Directness is evaluated only over the devices actually driven in the
        # current mode: cooling only ever commands ACs (TRVs are turned off),
        # heating can command both. Including mode-irrelevant devices in the
        # check previously made a room with a direct AC + a proportional TRV
        # display the TRV's proportional boost value for the AC too, even
        # though async_apply() (see mpc_controller) already sends the correct
        # direct target to the AC. (#device_setpoint mixed-mode display bug)
        _mode_relevant_eids: set[str] = (
            set(get_ac_eids(_room_devices)) if mode == MODE_COOLING else set(get_all_entity_ids(_room_devices))
        )
        if mode == MODE_HEATING:
            _mode_relevant_eids -= acs_not_heating(room, outdoor_heating_max=_heating_max(settings))
        _shown_acs = [eid for eid in get_ac_eids(_room_devices) if eid in _mode_relevant_eids]
        _all_direct = bool(_mode_relevant_eids) and _mode_relevant_eids <= _direct_eids
        _direct_offsets = get_setpoint_offsets(_room_devices) if has_external_sensor else {}
        # One shown value only when every driven device agrees on the offset
        _relevant_offsets = {_direct_offsets.get(eid, 0.0) for eid in _mode_relevant_eids}
        _display_offset = _relevant_offsets.pop() if _all_direct and len(_relevant_offsets) == 1 else 0.0
        # Same rule for the learned AC sensor offset: shown only when the room's proportional ACs agree
        _head_shift = 0.0
        if has_external_sensor and mode in (MODE_HEATING, MODE_COOLING):
            _intent = "heat" if mode == MODE_HEATING else "cool"
            _shifts = {self.head_offsets.offset(eid, _intent) for eid in _shown_acs if eid not in _direct_eids}
            _head_shift = _shifts.pop() if len(_shifts) == 1 else 0.0
        _ac_heat_shifts = (
            {
                eid: self.head_offsets.offset(eid, "heat")
                for eid in get_ac_eids(_room_devices)
                if eid not in _direct_eids
            }
            if has_external_sensor
            else {}
        )
        _ac_boosts = _ac_boost_limits(_room_devices, _direct_eids, settings)
        # One shown limit only when the room's proportional ACs agree, like the head offset
        _shown_boosts = {boost for eid, boost in _ac_boosts.items() if eid in _shown_acs}

        return {
            "area_id": area_id,
            "current_temp": current_temp,
            "current_temp_raw": current_temp_raw,
            "current_humidity": current_humidity,
            "target_temp": target_temp,
            "heat_target": targets.heat,
            "cool_target": targets.cool,
            "schedule_temp_warnings": schedule_temp_warnings,
            "mode": display_mode,
            "commanded_mode": mode,
            "heating_power": round(display_pf * 100) if display_mode != MODE_IDLE else 0,
            "device_setpoint": self._compute_device_setpoint_orchestrated(
                heat_source_plan,
                current_temp,
                target_temp,
                device_max_temp,
                ac_device_max_temp,
                direct_eids=_direct_eids,
                direct_offsets=_direct_offsets,
                direct_target=direct_target,
                head_offsets=_ac_heat_shifts,
                boost_caps=boost_caps,
                ac_boosts=_ac_boosts,
            )
            if heat_source_plan is not None
            else self._compute_device_setpoint(
                mode,
                power_fraction,
                current_temp,
                target_temp,
                has_external_sensor,
                device_max_temp=device_max_temp,
                ac_device_max_temp=ac_device_max_temp,
                device_min_temp=device_min_temp,
                has_thermostats=bool(get_trv_eids(_room_devices)),
                has_acs=bool(_shown_acs),
                all_direct=_all_direct,
                direct_offset=_display_offset,
                direct_target=direct_target,
                head_offset=_head_shift,
                boost_caps=boost_caps,
                ac_boost=_shown_boosts.pop() if len(_shown_boosts) == 1 else None,
            ),
            "window_open": window_open,
            "external_heat_active": external_heat_active,
            # End of the cooldown once the source is out, None while it burns
            "external_heat_until": self.external_heat_manager.active_until(area_id) if external_heat_active else None,
            **build_override_live(
                room,
                suppressed=is_override_suppressed(room, settings, presence_away),
            ),
            "active_schedule_index": self._get_active_schedule_index(room),
            "confidence": self.model_manager.get_confidence(area_id),
            "mpc_active": mpc_active,
            "preheat": preheat,
            "setback": setback,
            "presence_away": presence_away,
            "occupancy_vacant": occupancy_vacant,
            "force_off": force_off,
            "mold_risk_level": mold_risk_level,
            "mold_surface_rh": (round(mold_surface_rh, 1) if mold_surface_rh is not None else None),
            "mold_surface_temp": (round(mold_surface_temp, 1) if mold_surface_temp is not None else None),
            "mold_prevention_active": mold_prevention_active_room,
            "mold_prevention_delta": mold_prevention_temp_delta,
            # Valves held open after an overheat-protected boiler stop; until None while the boiler still runs
            "overheat_hold_active": overheat_hold[0],
            "overheat_hold_until": overheat_hold[1],
            "target_reason": target_reason,
            "mold_boost": mold_boost,
            "price_shift_heat": price_shift[0],
            "price_shift_cool": price_shift[1],
            "price_level": self._price_manager.signal.current_level if self._price_manager.signal else None,
            "dehumidifier_active": self._dehumidifier_manager.is_running(area_id),
            "dehumidifier_lower_bound": room.get("dehumidifier_lower_bound", 50),
            **self._dehumidifier_state(area_id),
            "shading_factor": shading_factor,
            "q_occupancy": q_occupancy,
            "q_residual": q_residual,
            "n_observations": self.model_manager.get_n_observations(area_id),
            "blind_position": (self._cover_orchestrator.get_current_position(area_id) if cover_eids else None),
            "cover_auto_paused": (self._cover_orchestrator.is_user_override_active(area_id) if cover_eids else False),
            "cover_override_until": (self._cover_orchestrator.get_user_override_until(area_id) if cover_eids else None),
            "cover_reason": (cover_result.decision.reason if cover_eids else ""),
            "cover_forced_reason": (cover_result.forced_reason if cover_eids else ""),
            "active_cover_schedule_index": (cover_result.active_cover_schedule_index if cover_eids else -1),
            "active_heat_sources": self.heat_source_states.get(area_id),
            **(
                heat_source_live
                or {
                    "heat_source_mode": "auto",
                    "heat_source_mode_origin": "default",
                    "heat_source_override": None,
                    "heat_source_override_until": None,
                    "heat_source_schedule_index": -1,
                    "heat_source_next_change": None,
                    "heat_source_waiting": False,
                    "heat_source_reason": "",
                    "heat_source_configuration_warning": "",
                    "heat_source_schedule_warnings": [],
                }
            ),
            "ac_cheap_heating_allowed": bool(room.get("ac_cheap_heating_allowed", False)),
            **(household_state or {}),
            "compressor_protection_active": compressor_protection_reason is not None,
            "compressor_protection_reason": compressor_protection_reason,
            "compressor_protection_until": compressor_protection_until,
            "coil_dry_active": bool(coil_dry and coil_dry.active),
            "coil_dry_phase": coil_dry.phase if coil_dry else None,
            "coil_dry_until": coil_dry.until if coil_dry else None,
            "coil_dry_entities": sorted(coil_dry.controlled_eids) if coil_dry else [],
        }

    def _read_flow_temp(self, settings: dict) -> float | None:
        """Boiler flow temperature in °C for the analytics history (#251); never a control input."""
        sensor_id = settings.get("flow_temp_sensor")
        raw = read_sensor_value(self.hass, sensor_id, "global", "flow temperature")
        if raw is None:
            return None
        return round(ha_temp_to_celsius(self.hass, raw, entity_id=sensor_id), 2)

    @staticmethod
    def _shows_flow_temp(room: dict) -> bool:
        """Only rooms on the radiators: the boiler's flow says nothing about an AC."""
        return bool(get_trv_eids(room.get("devices", []))) and not room.get("is_outdoor", False)

    async def _async_check_batteries(self, rooms: dict, settings: dict, room_states: dict[str, dict]) -> None:
        """Battery of every room device (#229): live ``battery`` per room and the optional message."""
        try:
            issues = await self._batteries.async_update(
                {area_id: rooms[area_id] for area_id in room_states if area_id in rooms},
                {area_id: _get_area_name(self.hass, area_id) for area_id in room_states},
                settings,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Battery check failed", exc_info=True)
            issues = {}
        for area_id, rs in room_states.items():
            rs["battery"] = issues.get(area_id, [])

    async def _async_record_recent_temps(self, room_states: dict[str, dict]) -> None:
        """Feed the short series the dashboard cards draw; seeded from the history once per room."""
        now = time.time()
        for area_id, rs in room_states.items():
            if self.recent_temps.needs_seed(area_id) and self.history_store:
                try:
                    rows = await self.hass.async_add_executor_job(
                        self.history_store.read_detail, area_id, RECENT_WINDOW_S
                    )
                except Exception:  # a history file error must not stop control
                    _LOGGER.debug("Room '%s': reading recent history failed", area_id, exc_info=True)
                    rows = []
                self.recent_temps.seed(area_id, rows, now)
            target = self.recent_temps.target_for(
                area_id, rs.get("mode"), rs.get("heat_target"), rs.get("target_temp"), rs.get("cool_target")
            )
            self.recent_temps.add(area_id, now, rs.get("current_temp"), target)

    def _dehumidifier_state(self, area_id: str) -> dict:
        """The room's dehumidifier status, airing recommendation and today's usage for the panel."""
        manager = self._dehumidifier_manager
        stats = manager.stats(area_id)
        ventilation = manager.ventilation(area_id)
        return {
            "dehumidifier_status": manager.status(area_id),
            "dehumidifier_runtime_today": round(stats.runtime_s / 60),
            "ventilation_recommended": ventilation is not None,
            "ventilation_indoor_ah": ventilation[0] if ventilation else None,
            "ventilation_outdoor_ah": ventilation[1] if ventilation else None,
        }
