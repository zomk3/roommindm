"""Humidity, air quality, ventilation, room fans and AC drying of the rooms."""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.core import HomeAssistant

from ..const import (
    CLIMATE_MODE_HEAT_ONLY,
    DEFAULT_CO2_THRESHOLD,
    MODE_HEATING,
    TargetTemps,
)
from ..control.mpc_controller import (
    MPCController,
)
from ..managers.ac_dry_manager import AcDryManager, AcDryRoomResult, dry_stop_temp
from ..managers.air_quality_manager import AirQualityTracker, VentilationController
from ..managers.compressor_group_manager import (
    CompressorGroupManager,
)
from ..managers.dehumidifier_manager import DehumidifierManager
from ..managers.humidity_manager import (
    HUMIDITY_HIGH,
    HUMIDITY_LOW,
    HumidityTracker,
    humidity_device_claims,
    humidity_limits,
    humidity_regulated,
)
from ..managers.room_fan_manager import RoomFanTracker, room_fan_claims
from ..store import get_store
from ..utils.area_utils import rooms_with_area
from ..utils.device_utils import (
    get_ac_eids,
    get_all_entity_ids,
    get_coil_dry_config,
)
from ..utils.sensor_utils import read_sensor_value
from .shared import _NO_AIR_QUALITY, _NO_HUMIDITY_CONTROL, has_air_quality_sensor

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


class HumidityAirMixin:
    """Humidity, air quality, ventilation, room fans and AC drying of the rooms. Part of RoomMindCoordinator."""

    _fed_masters: dict[str, str]
    _members_run_against: Any
    _shared_eids: Any
    _ac_dry: AcDryManager
    _air_quality: AirQualityTracker
    _dehumidifier_manager: DehumidifierManager
    _held_by_uniform_group: Any
    _humidity: HumidityTracker
    _humidity_devices: VentilationController
    _humidity_vent_rooms_saved: list[str]
    _room_fan: RoomFanTracker
    _room_fans: VentilationController
    _ventilation: VentilationController
    compressor_manager: CompressorGroupManager
    hass: HomeAssistant
    outdoor_humidity: float | None
    outdoor_temp_effective: float | None

    def _evaluate_air_quality(self, area_id: str, room: dict) -> dict[str, Any]:
        """CO2/VOC readings and whether the air is bad, with hysteresis (#267).

        Judged whatever climate control does: the binary sensor and the hint are a measurement,
        like the mold risk. Without a VOC threshold the VOC reading is shown, not judged.
        """
        now = time.time()
        result = dict(_NO_AIR_QUALITY)
        bad: list[str] = []
        # A run RoomMind started before a restart or reload: its air was bad then, unless it ran for humidity
        venting = (
            self._ventilation.is_running(room.get("ventilation_entity") or "")
            and not self._humidity.vented_before(area_id)
            and not self._humidity.is_venting(area_id)
        )
        for kind, threshold in (
            ("co2", room.get("co2_threshold") or DEFAULT_CO2_THRESHOLD),
            ("voc", room.get("voc_threshold")),
        ):
            sensor = room.get(f"{kind}_sensor")
            if not sensor:
                continue
            value = read_sensor_value(self.hass, sensor, area_id, kind.upper())
            result[kind] = value
            if self._air_quality.evaluate(area_id, kind, value, threshold, now, assume_bad=venting):
                bad.append(kind)
        result["air_quality_bad"] = bool(bad)
        result["air_quality_reason"] = bad[0] if bad else None
        return result

    def _evaluate_humidity(
        self,
        area_id: str,
        room: dict,
        current_temp: float | None,
        current_humidity: float | None,
        control_active: bool,
        *,
        ventilation_quiet: bool = False,
    ) -> dict[str, Any]:
        """Whether the room is past its humidity limits, with hysteresis (#518, #526).

        Judged before any device control of the cycle, whatever climate control does (like the air
        quality), so device control later in the cycle can use ``humidity_high``. Ventilation for
        humidity only under climate control and while the outdoor air is drier, if an outdoor
        humidity sensor tells.
        """
        result = dict(_NO_HUMIDITY_CONTROL)
        if not humidity_regulated(room):
            self._humidity.remove_room(area_id)
            return result
        low, high = humidity_limits(room)
        # A device RoomMind runs since before a restart or reload for this room's humidity: the room
        # was past its limit then. The ventilation only if it ran for humidity, not for CO2/VOC
        assume = None
        if self._humidity_devices.is_running(room.get("humidifier_entity") or "") and low is not None:
            assume = HUMIDITY_LOW
        elif high is not None and (
            self._humidity_devices.is_running(room.get("dehumidifier_entity") or "")
            or (
                self._humidity.vented_before(area_id)
                and self._ventilation.is_running(room.get("ventilation_entity") or "")
            )
            or bool(self._ac_dry.running_eids(area_id))
            or any(self._ac_dry.is_running(eid) for eid in self._shared_eids(area_id, room))
        ):
            assume = HUMIDITY_HIGH
        level = self._humidity.evaluate(area_id, current_humidity, low, high, time.time(), assume=assume)
        result["humidity_high"] = level == HUMIDITY_HIGH
        result["humidity_low"] = level == HUMIDITY_LOW
        controlled = control_active and room.get("climate_control_enabled", True)
        if level == HUMIDITY_HIGH and room.get("ventilation_entity") and controlled:
            if ventilation_quiet:
                # Quiet hours keep the fan off: judge the outdoor air as for a start, not a running fan
                self._humidity.stop_venting(area_id)
            dries = self._humidity.ventilation_dries(
                area_id, current_temp, current_humidity, self.outdoor_temp_effective, self.outdoor_humidity
            )
            result["humidity_ventilate"] = dries
            result["humidity_vent_blocked"] = not dries
        else:
            self._humidity.stop_venting(area_id)
        return result

    async def _async_process_ac_dry(
        self,
        area_id: str,
        room: dict,
        settings: dict,
        controller: MPCController,
        targets: TargetTemps,
        *,
        mode: str,
        too_humid: bool,
        has_external_sensor: bool,
        climate_active: bool,
        waiting_for_data: bool,
        window_open: bool,
        force_off: bool,
        current_temp: float | None,
        compressor_forced_on: set[str],
        blocked_eids: set[str],
        stop_temp: float | None = None,
    ) -> AcDryRoomResult:
        """Run the room's ACs in dry while it is too humid and needs neither heating nor cooling (#440).

        Only with a room sensor (in Managed mode the unit regulates itself, idle means nothing),
        an upper humidity limit, the room's ``ac_dry_enabled`` (default on) and no dehumidifier
        of the room's own that reads (that one is the tool the user picked; the AC steps in once
        it was unavailable for some minutes), and only where the room may cool now: dry is a cooling cycle, so heat only rooms and an outdoor temperature
        below the cooling minimum keep it off.
        """
        dehumidifier = room.get("dehumidifier_entity") or ""
        dehumidifier_state = self.hass.states.get(dehumidifier) if dehumidifier else None
        dehumidifier_reads = (
            dehumidifier_state is not None and dehumidifier_state.state not in ("unavailable", "unknown")
            if dehumidifier
            else None
        )
        allowed = (
            has_external_sensor
            and humidity_regulated(room)
            and humidity_limits(room)[1] is not None
            and room.get("ac_dry_enabled", True)
            and not force_off
            and room.get("climate_mode", "auto") != CLIMATE_MODE_HEAT_ONLY
        )
        heat = controller.direct_target(MODE_HEATING, targets.heat) if targets.heat is not None else None
        own_eids = set(get_all_entity_ids(room.get("devices", [])))
        group_conflicts = (
            {
                eid: self.compressor_manager.conflicting_modes(eid, resting=False, group_id=self._fed_masters.get(eid))
                for eid in get_ac_eids(room.get("devices", []))
            }
            if climate_active
            else {}
        )
        return await self._ac_dry.async_process_room(
            area_id=area_id,
            room=room,
            mode=mode,
            too_humid=too_humid,
            allowed=allowed,
            may_cool=controller.can_heat_cool()[1],
            control_active=climate_active,
            window_open=window_open,
            dehumidifier_reads=dehumidifier_reads,
            waiting=waiting_for_data,
            room_temp=current_temp,
            stop_temp=stop_temp
            if stop_temp is not None
            else dry_stop_temp(heat, targets.cool, room.get("climate_mode", "auto")),
            compressor_forced_on=compressor_forced_on,
            blocked_eids=blocked_eids,
            group_conflicts=group_conflicts,
            can_start=lambda eid: (
                self.compressor_manager.check_can_activate(eid)
                and not self._held_by_uniform_group(eid, "cool", own_eids)
                and not self._members_run_against(eid, "cool")
            ),
            # Coil dry runs after dry (it wetted the coil) and ends in the idle action
            coil_dry_follows=lambda eid: get_coil_dry_config(room.get("devices", []), eid, settings).enabled,
            switched_off=force_off,
        )

    async def _async_reconcile_ventilation(self, settings: dict, room_states: dict[str, dict]) -> None:
        """Run each room's ventilation entity while its air is bad (#267).

        Against the live store: a room deleted or an entity removed during the cycle no longer
        claims its unit, which then goes off if RoomMind switched it on. Rooms under climate
        control off claim nothing either (#36: nothing switched on; a unit RoomMind runs goes
        off once). One entity in several rooms runs while any of them needs it. A room with an
        upper humidity limit also wants it while too humid and the outdoor air dries (#526): one
        controller for both, so neither trigger switches off what the other still needs.
        """
        rooms = rooms_with_area(self.hass, get_store(self.hass).get_rooms())
        wanted: dict[str, bool] = {}
        blocked: set[str] = set()
        if settings.get("climate_control_active", True):
            for area_id, room in rooms.items():
                entity_id = room.get("ventilation_entity")
                if (
                    not entity_id
                    or not (has_air_quality_sensor(room) or humidity_regulated(room))
                    or not room.get("climate_control_enabled", True)
                ):
                    continue
                rs = room_states.get(area_id) or {}
                if rs.get("ventilation_quiet"):
                    blocked.add(entity_id)
                    continue
                bad = bool(rs.get("air_quality_bad")) or bool(rs.get("humidity_ventilate"))
                wanted[entity_id] = wanted.get(entity_id, False) or bad
        for entity_id in blocked:
            wanted.pop(entity_id, None)
        try:
            await self._ventilation.async_reconcile(wanted, time.time(), blocked)
        except Exception:  # one device group's failure must not stop the cycle
            _LOGGER.warning("Ventilation control failed", exc_info=True)
        for area_id, rs in room_states.items():
            entity_id = (rooms.get(area_id) or {}).get("ventilation_entity")
            rs["ventilation_active"] = bool(entity_id and self._ventilation.is_running(entity_id))
        if self._ventilation.dirty:
            await get_store(self.hass).async_save_settings({"ventilation_state": self._ventilation.get_state()})
            self._ventilation.dirty = False

    async def _async_reconcile_humidity_devices(self, settings: dict, room_states: dict[str, dict]) -> None:
        """Run each room's dehumidifier while too humid and its humidifier while too dry (#518).

        Like the ventilation: against the live store, nothing for rooms under climate control off
        (an owned device goes off once), an open window switches them off at once. Vacation and
        presence do not matter: the limits guard the building, not a comfort target.
        """
        rooms = rooms_with_area(self.hass, get_store(self.hass).get_rooms())
        controlled = (
            {a: r for a, r in rooms.items() if r.get("climate_control_enabled", True)}
            if settings.get("climate_control_active", True)
            else {}
        )
        wanted, blocked = humidity_device_claims(controlled, room_states, self.hass.states.get)
        try:
            await self._humidity_devices.async_reconcile(wanted, time.time(), blocked)
        except Exception:  # one device group's failure must not stop the cycle
            _LOGGER.warning("Humidity device control failed", exc_info=True)
        for area_id, rs in room_states.items():
            room = rooms.get(area_id) or {}
            for key, field in (
                ("dehumidifier_active", "dehumidifier_entity"),
                ("humidifier_active", "humidifier_entity"),
            ):
                entity_id = room.get(field)
                running = bool(entity_id and humidity_regulated(room) and self._humidity_devices.is_running(entity_id))
                if key == "dehumidifier_active":
                    running = running or self._dehumidifier_manager.is_running(area_id)
                rs[key] = running
        changes: dict[str, Any] = {}
        if self._humidity_devices.dirty:
            changes["humidity_device_state"] = self._humidity_devices.get_state()
        venting = self._humidity.venting_rooms()
        if venting != self._humidity_vent_rooms_saved:
            changes["humidity_vent_rooms"] = venting
        if changes:
            await get_store(self.hass).async_save_settings(changes)
            self._humidity_devices.dirty = False
            self._humidity_vent_rooms_saved = venting

    async def _async_reconcile_room_fans(self, settings: dict, room_states: dict[str, dict]) -> None:
        """Run each room's fan while the room heats or cools, as set per room (#266).

        Like the humidity devices: against the live store, nothing for rooms under climate control
        off (an owned fan goes off once), an open window switches it off at once.
        """
        rooms = rooms_with_area(self.hass, get_store(self.hass).get_rooms())
        controlled = (
            {a: r for a, r in rooms.items() if r.get("climate_control_enabled", True)}
            if settings.get("climate_control_active", True)
            else {}
        )
        now = time.time()
        wanted, blocked = room_fan_claims(controlled, room_states, self._room_fan, now, self._room_fans.is_running)
        try:
            await self._room_fans.async_reconcile(wanted, now, blocked)
        except Exception:  # one device group's failure must not stop the cycle
            _LOGGER.warning("Room fan control failed", exc_info=True)
        for area_id, rs in room_states.items():
            entity_id = (rooms.get(area_id) or {}).get("room_fan_entity")
            rs["room_fan_active"] = bool(entity_id and self._room_fans.is_running(entity_id))
        if self._room_fans.dirty:
            await get_store(self.hass).async_save_settings({"room_fan_state": self._room_fans.get_state()})
            self._room_fans.dirty = False
