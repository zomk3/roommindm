"""Room and outdoor readings: temperature and humidity sensors, windows, outdoor fallback, mold risk."""

from __future__ import annotations

import logging
import time
from typing import Any

from homeassistant.components.persistent_notification import async_create as async_create_notification
from homeassistant.components.persistent_notification import async_dismiss as async_dismiss_notification
from homeassistant.core import CoreState, HomeAssistant

from ..const import (
    MAX_SENSOR_STALENESS,
    OUTDOOR_UNAVAILABLE_NOTIFICATION_ID,
    OUTDOOR_UNAVAILABLE_NOTIFY_CYCLES,
)
from ..control.mpc_controller import (
    check_acs_can_heat,
    get_can_heat_cool,
)
from ..managers.mold_manager import MoldManager
from ..managers.window_detector import WindowDetector
from ..utils.device_utils import get_ac_eids
from ..utils.schedule_utils import (
    resolve_schedule_index,
)
from ..utils.sensor_utils import read_sensor_value
from ..utils.temp_utils import celsius_delta_to_ha, ha_temp_to_celsius, ha_temp_unit_str
from .shared import _get_area_name, _heating_max

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")

# After an AC stops, the air mixes with the colder (or warmer) walls: no sign of an open window
AC_SETTLE_S = 3600
# An exhaust fan that starts draws in cold air like a window; an hour later the room has its new level
FAN_SETTLE_S = 3600


class RoomSensorsMixin:
    """Room and outdoor readings: temperature and humidity sensors, windows, outdoor fallback, mold risk. Part of RoomMindCoordinator."""

    _ac_last_run: dict[str, float]
    _had_valid_temp: set[str]
    _mold_manager: MoldManager
    _outdoor_unavailable_cycles: int
    _outdoor_warning_sent: bool
    _read_device_temp: Any
    hass: HomeAssistant
    last_valid_temps: dict[str, tuple[float, float]]
    outdoor_temp: float | None
    outdoor_temp_effective: float | None
    window_detector: WindowDetector

    def _read_room_sensors(
        self,
        room: dict,
        area_id: str,
    ) -> tuple[float | None, float | None, float | None, bool]:
        """Read temperature and humidity sensors for a room.

        Returns (current_temp, current_temp_raw, current_humidity, has_external_sensor).
        """
        temp_sensor_id = room.get("temperature_sensor")
        has_external_sensor = bool(temp_sensor_id)

        raw_temp = read_sensor_value(self.hass, temp_sensor_id, area_id, "temperature")
        current_temp = (
            ha_temp_to_celsius(self.hass, raw_temp, entity_id=temp_sensor_id) if raw_temp is not None else None
        )

        # Fallback: read current_temperature from first thermostat/AC if no external sensor
        if current_temp is None and not has_external_sensor:
            raw_dev = self._read_device_temp(room)
            current_temp = ha_temp_to_celsius(self.hass, raw_dev) if raw_dev is not None else None

        # --- Sensor dropout fallback: use cached temp if fresh enough ---
        current_temp_raw = current_temp  # preserve original for EKF/history

        if current_temp is not None:
            self.last_valid_temps[area_id] = (current_temp, time.monotonic())
            self._had_valid_temp.add(area_id)
        elif area_id in self.last_valid_temps:
            cached_temp, cached_ts = self.last_valid_temps[area_id]
            if time.monotonic() - cached_ts < MAX_SENSOR_STALENESS:
                current_temp = cached_temp
                _LOGGER.debug(
                    "Room '%s': sensor unavailable, using cached temp %.1f°C (age %.0fs)",
                    area_id,
                    cached_temp,
                    time.monotonic() - cached_ts,
                )
            else:
                del self.last_valid_temps[area_id]

        current_humidity = read_sensor_value(self.hass, room.get("humidity_sensor"), area_id, "humidity")

        return current_temp, current_temp_raw, current_humidity, has_external_sensor

    def _resolve_outdoor_temp(self, settings: dict) -> tuple[float | None, str]:
        """Return (temp, source) for the current cycle.

        Source is one of:
          - "sensor": primary outdoor_temp_sensor delivered a value
          - "weather": weather_entity attribute "temperature" delivered a value
          - "none": neither source available

        ``self.outdoor_temp`` remains the raw sensor reading for diagnostics;
        the result of this method is stored in ``self.outdoor_temp_effective``
        and is the canonical value all consumers (EKF, MPC, cover, heat-source,
        analytics, mold) use. EKF training is gated on a non-None effective
        temperature so the filter never trains with a degenerate fallback
        (e.g. room temp), which would cause the alpha state to drift to the
        upper bound — see #301.
        """
        if self.outdoor_temp is not None:
            return self.outdoor_temp, "sensor"

        weather_eid = settings.get("weather_entity") or ""
        if weather_eid:
            ws = self.hass.states.get(weather_eid)
            if ws is not None and ws.state not in ("unavailable", "unknown"):
                temp_attr = ws.attributes.get("temperature")
                if isinstance(temp_attr, (int, float)) and not isinstance(temp_attr, bool):
                    converted = ha_temp_to_celsius(self.hass, float(temp_attr), entity_id=weather_eid)
                    if converted is not None:
                        return converted, "weather"

        return None, "none"

    def _update_outdoor_unavailable_notification(self, settings: dict) -> None:
        """Track consecutive cycles without a valid outdoor temperature.

        After OUTDOOR_UNAVAILABLE_NOTIFY_CYCLES (default 60 ≈ 30 min) raise a
        single HA persistent notification informing the user that EKF training
        is paused. The notification clears as soon as a valid outdoor source
        returns. Suppressed entirely when the user disables it via the
        ``outdoor_unavailable_notify`` global setting.
        """
        if self.outdoor_temp_effective is not None:
            self._outdoor_unavailable_cycles = 0
            if self._outdoor_warning_sent:
                self._outdoor_warning_sent = False
                async_dismiss_notification(self.hass, OUTDOOR_UNAVAILABLE_NOTIFICATION_ID)
            return

        self._outdoor_unavailable_cycles += 1

        if self._outdoor_warning_sent:
            return
        if self._outdoor_unavailable_cycles < OUTDOOR_UNAVAILABLE_NOTIFY_CYCLES:
            return
        if not settings.get("outdoor_unavailable_notify", True):
            return

        sensor_id = settings.get("outdoor_temp_sensor") or "(not configured)"
        weather_eid = settings.get("weather_entity") or "(not configured)"
        message = (
            "RoomMind gets no outdoor temperature, so learning is paused in every "
            "room until one arrives again.\n\n"
            f"• Outdoor sensor: `{sensor_id}`\n"
            f"• Weather entity: `{weather_eid}`\n\n"
            "Check that the sensor reports values, or set a weather forecast in "
            "RoomMind under Settings › Sensors & data sources."
        )
        _LOGGER.warning(
            "Outdoor temperature unavailable for %d cycles — EKF learning paused",
            self._outdoor_unavailable_cycles,
        )
        async_create_notification(
            self.hass,
            message,
            title="RoomMind: no outdoor temperature",
            notification_id=OUTDOOR_UNAVAILABLE_NOTIFICATION_ID,
        )
        self._outdoor_warning_sent = True

    async def _evaluate_mold_risk(
        self,
        area_id: str,
        room: dict,
        current_temp: float | None,
        current_humidity: float | None,
        settings: dict,
    ) -> tuple[str, float | None, float | None, bool, float]:
        """Evaluate mold risk for a room.

        Returns (mold_risk_level, mold_surface_rh, mold_surface_temp,
                 mold_prevention_active, mold_prevention_delta).
        """
        mold = await self._mold_manager.evaluate(
            area_id,
            _get_area_name(self.hass, area_id),
            current_temp,
            current_humidity,
            self.outdoor_temp_effective,
            settings,
            celsius_delta_to_ha_fn=lambda d: celsius_delta_to_ha(self.hass, d),  # type: ignore[misc]
            ha_temp_unit_str_fn=lambda: ha_temp_unit_str(self.hass),  # type: ignore[misc]
            can_heat=get_can_heat_cool(
                room, acs_can_heat=check_acs_can_heat(self.hass, room, outdoor_heating_max=_heating_max(settings))
            )[0],
        )
        return (
            mold.risk_level,
            mold.surface_rh,
            mold.surface_temp,
            mold.prevention_active,
            mold.prevention_delta,
        )

    def _read_window_states(self, room: dict) -> dict[str, str | None]:
        """Return the raw state of each configured window/door sensor (None if it has no state object)."""
        states: dict[str, str | None] = {}
        for entity_id in room.get("window_sensors", []):
            state = self.hass.states.get(entity_id)
            states[entity_id] = state.state if state else None
        return states

    def _missing_window_sensors(self, states: dict[str, str | None]) -> frozenset[str]:
        """Return sensors without a state that HA also does not know in the entity registry.

        Only once HA is fully running: while it is still starting, entities may
        not be loaded yet, so a missing state means "not yet", not "gone".
        """
        stateless = [entity_id for entity_id, state in states.items() if state is None]
        if not stateless or self.hass.state is not CoreState.running:
            return frozenset()
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(self.hass)
        return frozenset(entity_id for entity_id in stateless if registry.async_get(entity_id) is None)

    def _detect_open_window(
        self, area_id: str, room: dict, temp: float | None, humidity: float | None, sensor_open: bool
    ) -> bool:
        """Whether an open window is assumed from the room's temperature (opt-in per room).

        Needs a room sensor: a thermostat's own reading falls whenever its radiator cools down.
        """
        sensor_id = room.get("temperature_sensor") or ""
        if not room.get("window_detection_enabled", False) or not sensor_id or sensor_id.startswith("climate."):
            self.window_detector.remove_room(area_id)
            return False
        if sensor_open:
            # The window sensor knows better; the fall it explains must not start a second pause
            self.window_detector.remove_room(area_id)
            return False
        now = time.time()
        return self.window_detector.observe(
            area_id,
            now,
            temp,
            self.outdoor_temp_effective,
            humidity,
            disturbed=self._ac_ran_recently(room, now) or self._fan_started_recently(room, now),
        )

    def _ac_ran_recently(self, room: dict, now: float) -> bool:
        """Whether an AC of the room runs or stopped less than ``AC_SETTLE_S`` ago."""
        recent = False
        for eid in get_ac_eids(room.get("devices", [])):
            state = self.hass.states.get(eid)
            if (
                state is not None
                and state.state not in ("off", "fan_only", "unavailable", "unknown")
                and state.attributes.get("hvac_action") not in ("idle", "off", "fan")
            ):
                self._ac_last_run[eid] = now
            recent = recent or now - self._ac_last_run.get(eid, 0.0) < AC_SETTLE_S
        return recent

    def _fan_started_recently(self, room: dict, now: float) -> bool:
        """Whether the room's exhaust fan runs since less than ``FAN_SETTLE_S``."""
        state = self.hass.states.get(room.get("ventilation_entity") or "")
        return state is not None and state.state == "on" and now - state.last_changed.timestamp() < FAN_SETTLE_S

    def _get_active_schedule_index(self, room: dict) -> int:
        """Return the index of the active schedule in room['schedules'].

        Returns -1 if there are no schedules.
        """

        return -1 if room.get("roommind_schedule_id") else resolve_schedule_index(self.hass, room)
