"""Target temperatures of a room: schedule, presence, vacancy, override and the reason shown."""

from __future__ import annotations

import logging
import time
from functools import partial
from typing import Any

from homeassistant.core import HomeAssistant

from ..const import (
    DEFAULT_COMFORT_COOL,
    DEFAULT_COMFORT_HEAT,
    DEFAULT_ECO_COOL,
    DEFAULT_ECO_HEAT,
    MAX_TARGET_TEMP,
    MIN_TARGET_TEMP,
    SCHEDULE_STATE_ON,
    TARGET_REASON_AWAY,
    TARGET_REASON_AWAY_SCHEDULE,
    TARGET_REASON_OVERRIDE,
    TARGET_REASON_VACANT,
    TARGET_REASON_VACATION,
    TargetTemps,
    has_override,
    is_override_suppressed,
)
from ..managers.price_manager import PriceManager
from ..store import get_store
from ..utils.schedule_utils import (
    away_capped,
    away_target_temps,
    cap_to_eco,
)
from ..utils.temp_utils import ha_temp_to_celsius

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


class TargetsMixin:
    """Target temperatures of a room: schedule, presence, vacancy, override and the reason shown. Part of RoomMindCoordinator."""

    _block_temp_warned: set[tuple[str, str, str]]
    _price_manager: PriceManager
    hass: HomeAssistant

    def _is_presence_away(self, room: dict, settings: dict) -> bool:
        """Return True if presence detection says all relevant persons are away."""
        from ..utils.presence_utils import is_presence_away

        return is_presence_away(self.hass, room, settings)  # all tracked persons are away

    def _warn_block_temp_rejected(self, area_id: str, field: str, raw: Any) -> None:
        """Log a rejected schedule block temperature once per distinct value.

        The coordinator re-resolves every 30s, so an unthrottled warning would
        add ~2880 identical lines per day for a single typo.
        """
        key = (area_id, field, str(raw))
        if key in self._block_temp_warned:
            return
        self._block_temp_warned.add(key)
        _LOGGER.warning(
            "Room '%s': schedule block %s=%r is outside the plausible range "
            "%.1f-%.1f C and was ignored - falling back to the comfort target. "
            "Check the schedule helper for a typo.",
            area_id,
            field,
            raw,
            MIN_TARGET_TEMP,
            MAX_TARGET_TEMP,
        )

    def _resolve_target_temps(
        self,
        room: dict,
        settings: dict,
        schedule_blocks: dict | None = None,
        schedule_entity_id: str | None = None,
        room_vacant: bool = False,
    ) -> TargetTemps:
        """Resolve dual heat/cool target temperatures (see _resolve_target_temps_and_reason)."""
        return self._resolve_target_temps_and_reason(room, settings, schedule_blocks, schedule_entity_id, room_vacant)[
            0
        ]

    def _resolve_target_temps_and_reason(
        self,
        room: dict,
        settings: dict,
        schedule_blocks: dict | None = None,
        schedule_entity_id: str | None = None,
        room_vacant: bool = False,
    ) -> tuple[TargetTemps, str]:
        """Resolve dual heat/cool target temperatures and what set them.

        The reason is one of the TARGET_REASON_* values, empty for the schedule (or
        comfort/eco without one); the analytics chart marks the target line with it.

        Priority: override > vacation > presence away > schedule block temp > comfort/eco.
        Returns TargetTemps(heat, cool). None values mean "force off".
        ``room_vacant`` caps the schedule result at eco (occupancy eco, #180).

        When ``presence_override`` is "pause" in settings and the room is
        currently presence-away (and not ``ignore_presence``), the override is
        held in the store but skipped here so the room follows the presence-away
        branch instead.
        """
        # 1. Override — split heat/cool dead-band (suppressed when presence-away clears it)
        override_heat = room.get("override_heat")
        override_cool = room.get("override_cool")
        override_until = room.get("override_until")
        if has_override(room):
            if override_until is None or time.time() < override_until:
                if not is_override_suppressed(room, settings, self._is_presence_away(room, settings)):
                    return TargetTemps(heat=override_heat, cool=override_cool), TARGET_REASON_OVERRIDE
            else:
                # Timed override has expired — auto-clear
                area_id = room.get("area_id", "unknown")
                store = get_store(self.hass)
                self.hass.async_create_task(
                    store.async_update_room(
                        area_id,
                        {
                            "override_heat": None,
                            "override_cool": None,
                            "override_until": None,
                            "override_type": None,
                        },
                    )
                )

        # 2. Vacation — heat setback, cooling stays at eco_cool
        vacation_until = settings.get("vacation_until")
        if vacation_until is not None:
            if time.time() < vacation_until:
                vacation_temp = settings.get("vacation_temp")
                if vacation_temp is not None:
                    t = float(vacation_temp)
                    eco_cool = room.get("eco_cool", DEFAULT_ECO_COOL)
                    return TargetTemps(heat=t, cool=max(t, eco_cool)), TARGET_REASON_VACATION
            else:
                self.hass.async_create_task(
                    get_store(self.hass).async_save_settings(
                        {
                            "vacation_until": None,
                        }
                    )
                )

        # 2.5 Presence-based eco or off (skip if room ignores presence)
        if not room.get("ignore_presence", False) and self._is_presence_away(room, settings):
            away_action = settings.get("presence_away_action", "eco")
            if away_action == "off":
                return TargetTemps(heat=None, cool=None), TARGET_REASON_AWAY
            eco_heat = room.get("eco_heat", room.get("eco_temp", DEFAULT_ECO_HEAT))
            eco_cool = room.get("eco_cool", DEFAULT_ECO_COOL)
            if away_action == "away":
                away_heat = room.get("away_heat")
                away_cool = room.get("away_cool")
                targets = away_target_temps(
                    away_heat,
                    away_cool,
                    eco_heat,
                    eco_cool,
                    lambda: self._schedule_targets_at_home(
                        room, settings, schedule_blocks, schedule_entity_id, room_vacant
                    ),
                )
                held_back = away_capped(targets, away_heat, away_cool, eco_heat, eco_cool)
                return targets, TARGET_REASON_AWAY_SCHEDULE if held_back else TARGET_REASON_AWAY
            return TargetTemps(heat=eco_heat, cool=eco_cool), TARGET_REASON_AWAY

        # 3. Schedule / comfort / eco
        targets = self._resolve_schedule_targets(room, settings, schedule_blocks, schedule_entity_id)
        if room_vacant:
            capped = self._cap_vacant(room, targets)
            # Only an empty room that actually lowered the schedule is worth naming
            return capped, TARGET_REASON_VACANT if capped != targets else ""
        return targets, ""

    @staticmethod
    def _cap_vacant(room: dict, targets: TargetTemps) -> TargetTemps:
        return cap_to_eco(
            targets,
            room.get("eco_heat", room.get("eco_temp", DEFAULT_ECO_HEAT)),
            room.get("eco_cool", DEFAULT_ECO_COOL),
        )

    def _schedule_targets_at_home(
        self,
        room: dict,
        settings: dict,
        schedule_blocks: dict | None,
        schedule_entity_id: str | None,
        room_vacant: bool,
    ) -> TargetTemps:
        """What step 3 would resolve if someone were home, the bound for the away level."""
        from ..utils.schedule_utils import at_home_price_shift

        targets = self._resolve_schedule_targets(room, settings, schedule_blocks, schedule_entity_id)
        if room_vacant:
            return self._cap_vacant(room, targets)
        now = time.time()
        return at_home_price_shift(now, room, settings, self._price_manager.signal)(targets)

    def _resolve_schedule_targets(
        self,
        room: dict,
        settings: dict,
        schedule_blocks: dict | None,
        schedule_entity_id: str | None,
    ) -> TargetTemps:
        """Targets from the active schedule block, comfort without schedule, eco/off outside blocks."""
        from ..utils.schedule_utils import find_active_block, sanitize_block_temp

        comfort_heat = room.get("comfort_heat", room.get("comfort_temp", DEFAULT_COMFORT_HEAT))
        comfort_cool = room.get("comfort_cool", DEFAULT_COMFORT_COOL)
        eco_heat = room.get("eco_heat", room.get("eco_temp", DEFAULT_ECO_HEAT))
        eco_cool = room.get("eco_cool", DEFAULT_ECO_COOL)

        if room.get("roommind_schedule_id"):
            from ..utils.schedule_utils import resolve_targets_at_time

            return resolve_targets_at_time(
                time.time(),
                schedule_blocks,
                None,
                None,
                None,
                None,
                None,
                comfort_heat,
                comfort_cool,
                eco_heat,
                eco_cool,
                schedule_off_action=settings.get("schedule_off_action", "eco"),
            )

        # schedule_entity_id is pre-resolved by the caller (_async_process_room) to avoid
        # a second resolve_schedule_index() call that could diverge if selector state changes.
        if not schedule_entity_id:
            return TargetTemps(heat=comfort_heat, cool=comfort_cool)

        state = self.hass.states.get(schedule_entity_id)
        state_unavailable = state is None or state.state in ("unavailable", "unknown")

        if state_unavailable:
            # #308 follow-up: when the schedule entity briefly flickers to
            # unavailable/unknown, derive on/off from cached blocks instead of
            # jumping to comfort_heat. Without cached blocks we have no signal,
            # so comfort_heat remains the last-resort fallback.
            if schedule_blocks is None:
                return TargetTemps(heat=comfort_heat, cool=comfort_cool)
            if find_active_block(schedule_blocks, time.time()) is None:
                if settings.get("schedule_off_action", "eco") == "off":
                    return TargetTemps(heat=None, cool=None)
                return TargetTemps(heat=eco_heat, cool=eco_cool)
            # Block is active right now: fall through to block resolution below.

        if state_unavailable or state.state == SCHEDULE_STATE_ON:
            if schedule_blocks is not None:
                # Read all temperature fields from block data.
                # HA does not expose custom data keys (heat_temperature, cool_temperature)
                # as entity state attributes, so schedule.get_schedule is required.
                block_data = find_active_block(schedule_blocks, time.time()) or {}
                heat_temp = block_data.get("heat_temperature")
                cool_temp = block_data.get("cool_temperature")
                block_temp = block_data.get("temperature")
            else:
                # Fallback when schedule.get_schedule is unavailable (non-schedule.* entity
                # or service failure). Works for temperature; heat/cool split will not resolve.
                heat_temp = state.attributes.get("heat_temperature")
                cool_temp = state.attributes.get("cool_temperature")
                block_temp = state.attributes.get("temperature")

            # Block values are unvalidated user YAML: a typo (110 instead of 11)
            # would be heated against for hours, so implausible values are
            # dropped in favour of the comfort fallback (#395).
            converter = partial(ha_temp_to_celsius, self.hass)
            area_id = room.get("area_id", "unknown")

            def _read(raw: Any, field: str) -> float | None:
                if raw is None:
                    return None
                val = sanitize_block_temp(raw, converter)
                if val is None:
                    self._warn_block_temp_rejected(area_id, field, raw)
                return val

            if heat_temp is not None or cool_temp is not None:
                h = _read(heat_temp, "heat_temperature")
                c = _read(cool_temp, "cool_temperature")
                return TargetTemps(
                    heat=h if h is not None else comfort_heat,
                    cool=c if c is not None else comfort_cool,
                )
            # Distinct name from the vacation branch's `t`, which is a plain float.
            single = _read(block_temp, "temperature")
            if single is not None:
                return TargetTemps(heat=single, cool=single)  # single-point
            return TargetTemps(heat=comfort_heat, cool=comfort_cool)

        # Schedule is "off" -> eco or off
        if settings.get("schedule_off_action", "eco") == "off":
            return TargetTemps(heat=None, cool=None)
        return TargetTemps(heat=eco_heat, cool=eco_cool)
