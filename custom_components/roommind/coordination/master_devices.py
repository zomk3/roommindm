"""Master devices and compressor groups: the shared outdoor unit, its zones and uniform modes."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import replace
from typing import Any

from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.event import async_call_later

from ..const import (
    DEFAULT_OUTDOOR_HEATING_MAX,
    MASTER_OFF_MODE_TEMPERATURE,
    MASTER_TEMPERATURE_TOLERANCE,
    MAX_SENSOR_STALENESS,
    MIN_POWER_FRACTION,
    MODE_COOLING,
    MODE_HEATING,
    MODE_IDLE,
    OVERHEAT_REFRESH_S,
    SHARED_CHANGEOVER_S,
    SHARED_MIN_OFF_S,
    async_device_call,
    is_override_active,
    is_override_off,
    make_roommind_context,
)
from ..control.mpc_controller import (
    acs_not_heating,
    command_backoff,
)
from ..managers.ac_dry_manager import AcDryManager
from ..managers.compressor_group_manager import (
    UNIFORM_MODE_CONFLICTS,
    CompressorGroupConfig,
    CompressorGroupManager,
    CompressorGroupState,
    resolve_master_action,
)
from ..managers.head_offset_tracker import HeadOffsetTracker, shared_offset_key
from ..managers.heat_source_orchestrator import HeatSourcePlan
from ..managers.master_setpoint import MasterSetpoints
from ..managers.shared_device_arbiter import ABSTAIN_PENDING, REASON_SELF_REGULATED, RoomVote
from ..managers.shared_device_controller import RoomShare, SharedDeviceController
from ..managers.valve_manager import ValveManager
from ..managers.window_manager import WindowManager
from ..store import get_store
from ..utils.device_utils import (
    get_ac_eids,
    get_all_entity_ids,
    get_cool_only_eids,
    room_contributes_to_group,
)
from ..utils.temp_utils import celsius_to_ha_temp, ha_temp_to_celsius, ha_temp_unit_str
from .shared import _heating_max

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


def _uniform_mode(state: Any) -> str | None:
    """The mode a unit holds on the shared circuit; heat_cool/auto by what it is doing (#533)."""
    if state is None:
        return None
    if state.state in ("heat_cool", "auto"):
        action = state.attributes.get("hvac_action")
        return {"heating": "heat", "preheating": "heat", "cooling": "cool", "drying": "dry", "fan": "fan_only"}.get(
            action
        )
    return str(state.state)


# Modes of a master that runs (or just ran) the cooling side
_MODE_OF_ACTION = {"heat": MODE_HEATING, "cool": MODE_COOLING}
_MASTER_COOLING_MODES = ("cool", "dry", "fan_only")


def _takes_setpoint(state: Any) -> bool:
    """Whether a climate entity takes a target temperature."""
    try:
        return bool(int(state.attributes.get("supported_features") or 0) & ClimateEntityFeature.TARGET_TEMPERATURE)
    except (TypeError, ValueError):
        return False


class MasterDevicesMixin:
    """Master device and compressor group control of RoomMindCoordinator (split out of coordinator.py)."""

    _drivers: dict[str, list[str]]
    _fed_masters: dict[str, str]
    _master_setpoints: MasterSetpoints
    _shared: SharedDeviceController
    _uniform_turns: dict[str, tuple[str, float]]
    head_offsets: HeadOffsetTracker
    valve_manager: ValveManager
    hass: HomeAssistant
    compressor_manager: CompressorGroupManager
    window_manager: WindowManager
    _ac_dry: AcDryManager
    outdoor_temp_effective: float | None
    _had_valid_temp: set[str]
    _startup_ts: float
    _master_delay_timers: dict[str, Callable[[], None]]
    _overheat_timers: dict[str, Callable[[], None]]
    _master_setpoint_warned: set[str]
    _uniform_claims: dict[str, str]
    _woken_zones: dict[str, str]
    async_request_refresh: Callable[[], Coroutine[Any, Any, None]]

    # ------------------------------------------------------------------
    # Master device control
    # ------------------------------------------------------------------

    def _collect_member_room_modes(
        self,
        members: list[str],
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> list[str]:
        """Collect room modes for rooms containing group member devices."""
        wishes = self._member_room_wishes(members, room_states, rooms_config, settings)
        modes = [mode for _, mode, _ in wishes]
        # A unit in dry needs the outdoor unit cooling, but never against a room that heats (#440)
        if any(drying for _, _, drying in wishes) and MODE_HEATING not in modes:
            modes.append(MODE_COOLING)
        return modes

    def _member_room_wishes(
        self,
        members: list[str],
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> list[tuple[str, str, bool]]:
        """(room, what it wants from the group, one of its units dries) per room with member devices.

        When heat-source orchestration is active for a room, the room is
        only counted if the orchestration decision includes this group's
        device types.  Prevents a boiler master from activating when only
        the AC (secondary) is heating, and vice versa. (#168) A heat only
        room with thermostats heats through its TRVs alone (#476).
        """
        if not settings.get("climate_control_active", True):
            return []
        member_set = set(members)
        wishes: list[tuple[str, str, bool]] = []
        for area_id, room in rooms_config.items():
            if not room.get("climate_control_enabled", True):
                continue
            if room.get("is_outdoor", False):
                continue
            device_eids = {d.get("entity_id", "") for d in room.get("devices", [])}
            if not (device_eids & member_set):
                continue
            rs = room_states.get(area_id)
            if not rs:
                continue
            commanded = rs.get("group_wanted_mode") or rs.get("commanded_mode", rs.get("mode", MODE_IDLE))
            if not rs.get("group_wanted_mode") and device_eids & member_set <= set(rs.get("shared_idle_devices") or ()):
                # Its other rooms keep the shared device from running for this one (#276)
                commanded = MODE_IDLE
            drying = commanded == MODE_IDLE and bool(member_set & set(rs.get("ac_dry_entities") or ()))
            if rs.get("managed_follows_group"):
                # Its heating is a placeholder: it counts with what its units do or read against its band
                doing = {
                    self._managed_vote(self.hass.states.get(e), rs.get("heat_target"), rs.get("cool_target"))
                    for e in device_eids & member_set
                }
                commanded = (
                    MODE_HEATING if MODE_HEATING in doing else MODE_COOLING if MODE_COOLING in doing else MODE_IDLE
                )

            # Heating only: skip this room when its active heat sources don't
            # include this group's device types.
            if commanded == MODE_HEATING and not self._heats_with_member(room, rs, member_set, _heating_max(settings)):
                if not self._cools_meanwhile(room, rs, member_set):
                    continue
                commanded = MODE_COOLING

            wishes.append((area_id, commanded, drying))
        return wishes

    def _cools_meanwhile(self, room: dict, room_state: dict, members: set[str]) -> bool:
        """Whether a cool-only unit of a Managed room in auto cools while its thermostats heat."""
        if room.get("temperature_sensor") or room.get("climate_mode", "auto") != "auto":
            return False
        states = (self.hass.states.get(eid) for eid in get_cool_only_eids(room.get("devices", [])) & members)
        return any(
            state is not None
            and state.state == "cool"
            and self._managed_vote(state, None, room_state.get("cool_target")) == MODE_COOLING
            for state in states
        )

    @staticmethod
    def _delivering_eids(
        room: dict, mode: str, heat_source_plan: HeatSourcePlan | None, outdoor_heating_max: float
    ) -> list[str]:
        """Devices that bring the room its heating or cooling this cycle."""
        devices = room.get("devices", [])
        if mode == MODE_COOLING:
            return get_ac_eids(devices)
        if heat_source_plan is not None and heat_source_plan.commands:
            return [c.entity_id for c in heat_source_plan.commands if c.active]
        not_heating = acs_not_heating(room, outdoor_heating_max=outdoor_heating_max)
        return [eid for eid in get_all_entity_ids(devices) if eid not in not_heating]

    @staticmethod
    def _member_room_count(members: list[str], rooms_config: dict[str, dict]) -> int:
        """Controlled rooms holding a device of the group: rooms needed never asks for more (at least 1)."""
        member_set = set(members)
        count = sum(
            1
            for room in rooms_config.values()
            if not room.get("is_outdoor", False)
            and room.get("climate_control_enabled", True)
            and member_set & {d.get("entity_id", "") for d in room.get("devices", [])}
        )
        return max(1, count)

    def _managed_vote(self, state: Any, heat_target: float | None, cool_target: float | None) -> str:
        """A Managed unit's vote in its uniform-mode group: what it does, else its reading against the band (#533)."""
        if state is None:
            return MODE_IDLE
        action = state.attributes.get("hvac_action")
        if action in ("heating", "preheating"):
            return MODE_HEATING
        if action in ("cooling", "drying"):
            return MODE_COOLING
        reading = state.attributes.get("current_temperature")
        if reading is None:
            return MODE_IDLE
        try:
            temp = ha_temp_to_celsius(self.hass, float(reading))
        except (TypeError, ValueError):
            return MODE_IDLE
        if cool_target is not None and temp > cool_target:
            return MODE_COOLING
        if heat_target is not None and temp < heat_target:
            return MODE_HEATING
        return MODE_IDLE

    def _seed_uniform_modes(self) -> None:
        """After a restart, read the way each uniform-mode group ran from its master or units (#533)."""
        for gid, group in self.compressor_manager.get_groups().items():
            state = self.compressor_manager.get_state(gid)
            if not group.enforce_uniform_mode or state is None or state.last_mode_action is not None:
                continue
            # A master kept in heat at its off temperature tells nothing about the way the group ran
            master_reads = group.master_entity and not (
                group.off_mode == MASTER_OFF_MODE_TEMPERATURE
                and group.sends_setpoint
                and group.off_temperature is not None
            )
            units = ([group.master_entity] if master_reads else []) + list(group.members)
            modes = [_uniform_mode(self.hass.states.get(e)) for e in units]
            for action in ("heat", "cool"):
                if action in modes or (action == "cool" and "dry" in modes):
                    self.compressor_manager.seed_last_mode(gid, action)
                    break

    def _group_keeps_last_mode(self, eid: str) -> bool:
        """Whether an idle uniform-mode group still counts as running the way it last did (#681).

        While that is recent, and as long as another unit rests in that mode and may start again.
        """
        gid = self.compressor_manager.get_group_for_entity(eid) or self._fed_masters.get(eid)
        group = self.compressor_manager.get_groups().get(gid) if gid is not None else None
        state = self.compressor_manager.get_state(gid) if gid is not None else None
        if gid is None or group is None or state is None or state.last_mode_action is None:
            return False
        if self.compressor_manager.last_mode_recent(gid):
            return True
        resting = {"cool", "dry"} if state.last_mode_action == "cool" else {state.last_mode_action}
        units = set(group.members)
        if group.master_entity in self._fed_masters:
            # A main device with rooms of its own rests like a member; any other only follows the group
            units.add(group.master_entity)
        return any(_uniform_mode(self.hass.states.get(m)) in resting for m in units - {eid})

    def _held_by_uniform_group(self, eid: str, action: str, own_eids: set[str]) -> bool:
        """Whether a uniform-mode group keeps ``eid`` from running ``action`` (#533).

        Against the applied group action, against the one it is turning to (a master refusing
        or delaying the switch), and while another member still runs the other way. A unit in
        its min run in the wanted mode finishes it.
        """
        gid = self.compressor_manager.get_group_for_entity(eid)
        group = self.compressor_manager.get_groups().get(gid) if gid is not None else None
        state = self.compressor_manager.get_state(gid) if gid is not None else None
        if gid is None or group is None or state is None or not group.enforce_uniform_mode:
            return False
        enforced = self.compressor_manager.get_enforced_action(eid)
        conflicting = self.compressor_manager.conflicting_modes(eid, resting=False)
        claimed = self._uniform_claims.get(gid)
        held = (
            (enforced in UNIFORM_MODE_CONFLICTS and enforced != action)
            or action in conflicting
            or (claimed is not None and claimed != action)
        )
        if not held and enforced != action:
            held = self._uniform_switch_pending(gid, group, action, own_eids, clear=False)
        if held and self.compressor_manager.check_must_stay_active(eid):
            # Its own min run in the wanted mode goes on; in the other mode the caller holds it there
            current = _uniform_mode(self.hass.states.get(eid))
            held = current is not None and current != action
        if not held:
            # A later room this cycle must not start the other way before any state shows it
            self._uniform_claims[gid] = action
        return held

    def _members_run_against(self, eid: str, action: str) -> bool:
        """Whether units of the uniform group behind this main device still run the other way (#533)."""
        gid = self._fed_masters.get(eid)
        group = self.compressor_manager.get_groups().get(gid) if gid is not None else None
        state = self.compressor_manager.get_state(gid) if gid is not None else None
        if group is None or state is None or not group.enforce_uniform_mode:
            return False
        # Only a look: _uniform_switch_pending would start the wait for a switch nobody asked the group for
        return any(
            _uniform_mode(self.hass.states.get(m)) in UNIFORM_MODE_CONFLICTS[action] for m in state.active_members
        )

    def _uniform_switch_pending(
        self, gid: str, group: CompressorGroupConfig, action: str, skip: set[str], *, clear: bool = True
    ) -> bool:
        """A member outside ``skip`` still runs the mode ``action`` conflicts with, and the wait is not over (#533).

        Only the master step (``clear``) ends the wait: a room skipping its own unit sees nothing busy
        where the master step still waits for that unit.
        """
        conflicting = UNIFORM_MODE_CONFLICTS.get(action, frozenset())
        state = self.compressor_manager.get_state(gid)
        ignored = state.switch_ignored if state is not None else {}
        modes = {m: _uniform_mode(self.hass.states.get(m)) for m in group.members if m not in skip}
        for m, mode in modes.items():
            if m in ignored and ignored[m] != mode:
                del ignored[m]  # changed its mode: counts again, with a fresh wait
                self.compressor_manager.clear_switch_wait(gid)
        # Waited for once does not count for a unit that has started a new run since
        busy = [
            m
            for m, mode in modes.items()
            if mode in conflicting and (m not in ignored or self.compressor_manager.check_must_stay_active(m))
        ]
        if not busy:
            if clear:
                self.compressor_manager.clear_switch_wait(gid)
            return False
        if any(self.compressor_manager.check_must_stay_active(m) for m in busy):
            return True
        if self.compressor_manager.switch_wait_over(gid, action):
            # Waited once for these: they do not hold the next switch again
            for m in busy:
                ignored[m] = modes[m] or ""
            return False
        return True

    def _outdoor_heating_max(self) -> float:
        """The global outdoor heating limit as stored, for helpers outside the room cycle."""
        return _heating_max(get_store(self.hass).get_settings())

    @staticmethod
    def _not_heating(room: dict, room_state: dict, outdoor_heating_max: float) -> frozenset[str]:
        """The room's ACs that do not heat this cycle; cheap-rate Heat Only heating lets them heat."""
        if room_state.get("ac_cheap_heating_allowed") or room_state.get("active_heat_sources") in ("secondary", "both"):
            return get_cool_only_eids(room.get("devices", []))
        return acs_not_heating(room, outdoor_heating_max=outdoor_heating_max)

    @staticmethod
    def _heats_with_member(room: dict, room_state: dict, members: set[str], outdoor_heating_max: float) -> bool:
        """Whether a heating room runs one of *members*, a group's units."""
        not_heating = MasterDevicesMixin._not_heating(room, room_state, outdoor_heating_max)
        heating = [d for d in room.get("devices", []) if d.get("entity_id", "") not in not_heating]
        if not_heating and not members.intersection(d.get("entity_id", "") for d in heating):
            return False
        orchestrated = room.get("heat_source_orchestration", False) or room_state.get("ac_cheap_heating_allowed")
        return room_contributes_to_group(
            heating, members, room_state.get("active_heat_sources") if orchestrated else None
        )

    def _waiting_for_first_reading(self, area_id: str) -> bool:
        """True while a room has had no valid reading since startup, within the grace period."""
        return area_id not in self._had_valid_temp and time.monotonic() - self._startup_ts < MAX_SENSOR_STALENESS

    def _any_member_room_waiting(self, members: list[str], rooms_config: dict[str, dict]) -> bool:
        """Return True when a member room has no temperature reading or window state yet."""
        member_set = set(members)
        for area_id, room in rooms_config.items():
            waiting_for_temp = bool(room.get("temperature_sensor")) and self._waiting_for_first_reading(area_id)
            if not waiting_for_temp and not self.window_manager.is_pending(area_id):
                continue
            if room.get("is_outdoor", False) or not room.get("climate_control_enabled", True):
                continue
            device_eids = {d.get("entity_id", "") for d in room.get("devices", [])}
            if device_eids & member_set:
                return True
        return False

    def _resolve_master_hvac_mode(self, master_entity: str, action: str) -> str | None:
        """Map action to supported hvac_mode for master entity. Returns None if unsupported."""
        state = self.hass.states.get(master_entity)
        if state is None or state.state in ("unavailable", "unknown"):
            return None
        supported = state.attributes.get("hvac_modes", [])
        if action == "idle":
            if "off" in supported:
                return "off"
            _LOGGER.warning(
                "Master '%s': 'off' not supported, cannot turn idle (available: %s)",
                master_entity,
                supported,
            )
            return None
        if action in supported:
            return action
        if "heat_cool" in supported:
            return "heat_cool"
        if "auto" in supported:
            return "auto"
        _LOGGER.warning(
            "Master '%s': mode '%s' not supported (available: %s)",
            master_entity,
            action,
            supported,
        )
        return None

    async def _async_wake_member_zone(
        self,
        group: CompressorGroupConfig,
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
    ) -> None:
        """Pre-activate a member zone for ducted multi-zone systems.

        Ducted systems (e.g. AirTouch) require at least one active zone
        before the outdoor unit can start.  When all zones are off, set
        one to fan_only (always available) to enable outdoor unit startup.
        """
        for eid in group.members:
            state = self.hass.states.get(eid)
            if state is not None and state.state not in ("off", "unavailable", "unknown"):
                return
            if self._ac_dry.is_running(eid):
                return  # switched to dry this cycle, its state not shown yet

        member_set = set(group.members)
        wake_eid: str | None = None
        # ACs of heat only rooms with thermostats never run there (#476)
        heating_max = self._outdoor_heating_max()
        sitting_out = {
            eid
            for area_id, room in rooms_config.items()
            for eid in self._not_heating(room, room_states.get(area_id, {}), heating_max)
        }

        for area_id, room in rooms_config.items():
            if not room.get("climate_control_enabled", True):
                continue
            if room.get("is_outdoor", False):
                continue
            rs = room_states.get(area_id)
            if not rs:
                continue
            commanded = rs.get("commanded_mode", rs.get("mode", MODE_IDLE))
            if commanded == MODE_IDLE:
                continue
            devices = room.get("devices", [])
            for dev in devices:
                eid = dev.get("entity_id", "")
                if (
                    eid not in member_set
                    or eid in (rs.get("shared_idle_devices") or ())
                    or (commanded == MODE_HEATING and not self._heats_with_member(room, rs, {eid}, heating_max))
                ):
                    continue
                zone_state = self.hass.states.get(eid)
                if zone_state and "fan_only" in (zone_state.attributes.get("hvac_modes") or []):
                    wake_eid = eid
                    break
            if wake_eid:
                break

        if not wake_eid:
            # A device of a resting room (#494) or of a room without control (#36)
            # would be woken with no cycle to switch it off again
            stored = get_store(self.hass).get_rooms()
            known = {
                eid
                for room in (*stored.values(), *rooms_config.values())
                for eid in get_all_entity_ids(room.get("devices", []))
            }
            controlled = {
                eid
                for room in rooms_config.values()
                if room.get("climate_control_enabled", True) and not room.get("is_outdoor", False)
                for eid in get_all_entity_ids(room.get("devices", []))
            }
            unruled = known - controlled
            # Switched off by hand: the user's off stays (#637)
            held_off = {
                eid
                for room in rooms_config.values()
                if is_override_active(room) and is_override_off(room)
                for eid in get_all_entity_ids(room.get("devices", []))
            }
            for eid in group.members:
                if eid in sitting_out or eid in unruled or eid in held_off:
                    continue
                zone_state = self.hass.states.get(eid)
                if zone_state and "fan_only" in (zone_state.attributes.get("hvac_modes") or []):
                    wake_eid = eid
                    break

        if not wake_eid:
            _LOGGER.debug(
                "Group '%s': no zone supports fan_only for pre-activation",
                group.name,
            )
            return

        try:
            if not await self._async_backed_off_call(
                "climate", "set_hvac_mode", {"entity_id": wake_eid, "hvac_mode": "fan_only"}
            ):
                return
            # Only a room's own cycle reports the zone stopped again; a zone of no room
            # would stay a running member for good and cancel the group's min run
            if any(wake_eid in get_all_entity_ids(r.get("devices", [])) for r in rooms_config.values()):
                self.compressor_manager.update_member(wake_eid, True)
            else:
                self._woken_zones[group.id] = wake_eid
            _LOGGER.debug(
                "Master '%s' (group '%s'): pre-activated zone '%s' (fan_only)",
                group.master_entity,
                group.name,
                wake_eid,
            )
        except Exception:  # a device's integration may raise anything from its service
            _LOGGER.warning(
                "Master '%s' (group '%s'): failed to pre-activate zone '%s'",
                group.master_entity,
                group.name,
                wake_eid,
                exc_info=True,
            )

    async def _async_release_woken_zone(self, gid: str, rooms_config: dict[str, dict]) -> None:
        """Switch a zone of no room off again that was woken for the master, once the master is idle.

        No room cycle ever sends that zone anything, so without this it ran fan_only for good.
        Left alone when a room took the zone over or someone switched it to another mode.
        """
        eid = self._woken_zones.pop(gid, None)
        if eid is None or any(eid in get_all_entity_ids(r.get("devices", [])) for r in rooms_config.values()):
            return
        state = self.hass.states.get(eid)
        if state is None or state.state != "fan_only":
            return
        try:
            if not await self._async_backed_off_call(
                "climate", "set_hvac_mode", {"entity_id": eid, "hvac_mode": "off"}
            ):
                self._woken_zones.setdefault(gid, eid)
        except Exception:  # a device's integration may raise anything from its service
            self._woken_zones.setdefault(gid, eid)
            _LOGGER.warning("Group '%s': failed to switch woken zone '%s' off", gid, eid, exc_info=True)

    async def _async_control_master_devices(
        self,
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> None:
        """Control master devices based on aggregate demand from member rooms.

        Groups with master_entity get climate commands + optional script.
        Groups with only action_script (no master_entity) get script-only mode.
        """
        if not settings.get("climate_control_active", True):
            for gid in self.compressor_manager.get_groups():
                self.compressor_manager.set_desired_action(gid, None)
                self.compressor_manager.clear_delay(gid)
                self.compressor_manager.clear_overheat(gid)
            return
        self._master_setpoints.prune(
            g.master_entity for g in self.compressor_manager.get_groups().values() if g.setpoint_from_rooms
        )
        for gid, group in self.compressor_manager.get_groups().items():
            if not group.master_entity and not group.action_script and not group.enforce_uniform_mode:
                self.compressor_manager.clear_overheat(gid)
                continue
            try:
                has_master = bool(group.master_entity)

                # 1. Check master entity availability (only when configured)
                master_state = None
                if has_master:
                    master_state = self.hass.states.get(group.master_entity)
                    if master_state is None or master_state.state in (
                        "unavailable",
                        "unknown",
                    ):
                        _LOGGER.warning(
                            "Master '%s' (group '%s'): entity unavailable, skipping",
                            group.master_entity,
                            group.name,
                        )
                        self.compressor_manager.note_master_readable(gid, False)
                        continue
                    self.compressor_manager.note_master_readable(gid, True)
                if group.master_entity in self._fed_masters:
                    await self._async_follow_fed_master(gid, group, master_state, rooms_config)
                    continue
                self.compressor_manager.set_held_back(gid, False)

                if group.setpoint_from_rooms:
                    self._observe_master_offsets(group, room_states, rooms_config)

                # 2./3. What the member rooms want
                new_action = self._wanted_master_action(gid, group, room_states, rooms_config, settings)
                # Others still want the master: rooms that stopped close as usual; else they are the last
                self.compressor_manager.note_overheat_wish(gid, new_action)

                # Startup guard: don't idle the master while a member room is
                # still waiting for its first temperature reading.
                if new_action == "idle" and self._any_member_room_waiting(group.members, rooms_config):
                    continue

                # Start delay / run-on: a switch the rooms want waits, a wish that returns switches nothing
                new_action, wait = self.compressor_manager.delayed_action(gid, new_action)
                if wait > 0:
                    self._schedule_master_delay_refresh(gid, wait)

                # All in the same mode: master and script switch only once no unit runs the other way (#533)
                if (
                    group.enforce_uniform_mode
                    and new_action != (self.compressor_manager.get_state(gid) or CompressorGroupState()).master_action
                    and self._uniform_switch_pending(gid, group, new_action, set())
                ):
                    _LOGGER.debug(
                        "Group '%s': switch to %s waits for units still in the other mode",
                        group.name,
                        new_action,
                    )
                    continue

                # 4. Get previous state for transition detection
                state = self.compressor_manager.get_state(gid)
                prev_action = state.master_action if state else None
                if new_action == prev_action:
                    self.compressor_manager.clear_switch_wait(gid)

                # 5. Control the master entity (when configured)
                if has_master and master_state is not None:
                    # Min-run/min-off guard: prevent master short-cycling
                    if not self.compressor_manager.check_master_can_switch(gid, new_action):
                        continue

                    votes = (
                        self._member_votes(group, _MODE_OF_ACTION[new_action], room_states, rooms_config, settings)
                        if group.setpoint_from_rooms and new_action in _MODE_OF_ACTION
                        else []
                    )
                    target = self._master_target(group, new_action, votes)
                    if target is None:
                        if new_action != "idle":
                            _LOGGER.warning(
                                "Master '%s' (group '%s'): cannot resolve mode for action '%s', skipping",
                                group.master_entity,
                                group.name,
                                new_action,
                            )
                        continue

                    # Redundancy check — compare with the entity's actual state
                    if self._master_matches(master_state, target):
                        self.compressor_manager.set_master_action(gid, new_action)
                        if new_action == "idle":
                            await self._async_release_woken_zone(gid, rooms_config)
                        # Still call script if action changed
                        if new_action != prev_action and group.action_script:
                            await self._call_action_script(group, state, new_action)
                        continue

                    # Pre-activate a zone for ducted multi-zone systems where
                    # the outdoor unit requires at least one active zone (#135).
                    # Not into fan_only for a uniform-mode group that starts heating (#533).
                    if (
                        new_action != "idle"
                        and (prev_action is None or prev_action == "idle")
                        and not (
                            group.enforce_uniform_mode and "fan_only" in UNIFORM_MODE_CONFLICTS.get(new_action, ())
                        )
                    ):
                        await self._async_wake_member_zone(group, room_states, rooms_config)

                    if not await self._async_command_master(group, master_state, target):
                        continue  # don't update state on failed command
                    if new_action == "idle":
                        await self._async_release_woken_zone(gid, rooms_config)

                # 6. Call action script on transition
                if new_action != prev_action and group.action_script:
                    await self._call_action_script(group, state, new_action)

                # 7. Update state + log transition
                if new_action != prev_action:
                    label = group.master_entity or group.action_script or f"group:{group.id}"
                    _LOGGER.info(
                        "Master '%s' (group '%s'): %s -> %s",
                        label,
                        group.name,
                        prev_action,
                        new_action,
                    )
                self.compressor_manager.set_master_action(gid, new_action)

            except Exception:  # one device group's failure must not stop the cycle
                _LOGGER.warning(
                    "Master device control failed for group '%s'",
                    group.name,
                    exc_info=True,
                )
            finally:
                self._schedule_overheat_refresh(gid)

    def _schedule_overheat_refresh(self, group_id: str) -> None:
        """Refresh after an overheat protection decision, and when a valve hold or wait ends."""
        changed = self.compressor_manager.end_overheat_cycle(group_id)
        left = OVERHEAT_REFRESH_S if changed else self.compressor_manager.overheat_hold_left(group_id)
        if (old := self._overheat_timers.pop(group_id, None)) is not None:
            old()
        if left <= 0:
            return

        async def _due(_now: Any) -> None:
            self._overheat_timers.pop(group_id, None)
            await self.async_request_refresh()

        self._overheat_timers[group_id] = async_call_later(self.hass, left + 0.1, _due)

    def _wanted_master_action(
        self,
        gid: str,
        group: CompressorGroupConfig,
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> str:
        action = resolve_master_action(
            self._collect_member_room_modes(group.members, room_states, rooms_config, settings),
            group.conflict_resolution,
            self.outdoor_temp_effective,
            settings.get("outdoor_heating_max", DEFAULT_OUTDOOR_HEATING_MAX),
            min(group.min_rooms, self._member_room_count(group.members, rooms_config)),
        )
        self.compressor_manager.set_desired_action(gid, action)
        return action

    def _member_votes(
        self,
        group: CompressorGroupConfig,
        mode: str,
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> list[RoomVote]:
        """The member rooms that want *mode* from their own devices, for the master they hang on."""
        votes = []
        for area_id, wish, _ in self._member_room_wishes(group.members, room_states, rooms_config, settings):
            if wish != mode:
                continue
            rs = room_states[area_id]
            targets = {MODE_HEATING: rs.get("heat_target"), MODE_COOLING: rs.get("cool_target")}
            ahead = rs.get("preheat")
            if ahead and ahead["mode"] == mode:
                targets[mode] = ahead["target"]
            power = rs.get("heating_power") or 0
            votes.append(
                RoomVote(
                    area_id=area_id,
                    mode=mode,
                    temp=rs.get("current_temp"),
                    heat_target=targets[MODE_HEATING],
                    cool_target=targets[MODE_COOLING],
                    power_fraction=max(MIN_POWER_FRACTION, power / 100),
                    fed=True,
                )
            )
        return votes

    def _uniform_master_action(
        self,
        group: CompressorGroupConfig,
        action: str,
        shares: list[RoomShare],
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> str:
        """The common mode of a uniform group whose master also has rooms of its own (#533).

        The group's conflict rule decides between them, but not for a mode another room is already
        further past than the winner needs it: the master would rest and nobody got anything.
        """
        votes = [v for s in shares if (v := s.votes[group.master_entity]).abstain is None]
        own = {v.mode for v in votes} - {MODE_IDLE}
        needed = min(group.min_rooms, self._member_room_count(group.members, rooms_config))
        for mode in (MODE_HEATING, MODE_COOLING):
            asking = self._member_votes(group, mode, room_states, rooms_config, settings)
            votes += asking if len(asking) >= needed else []
        modes = [v.mode for v in votes if v.mode != MODE_IDLE]
        if not modes:
            return action
        if not own:
            return self._held_uniform_direction(group, action, set(modes)) if action != "idle" else action
        viable = self._shared.arbiter.viable(group.master_entity, votes)
        action = resolve_master_action(
            viable if len(viable) == 1 else modes,
            group.conflict_resolution,
            self.outdoor_temp_effective,
            _heating_max(settings),
        )
        return self._held_uniform_direction(group, action, set(modes))

    def _held_uniform_direction(self, group: CompressorGroupConfig, action: str, modes: set[str]) -> str:
        """Keep the direction for a run and for the pause before it: near a tie noise would turn it all day."""
        now = time.time()
        held, since = self._uniform_turns.get(group.id, (None, 0.0))
        running = self._shared.arbiter.mode(group.master_entity)
        started = self._shared.arbiter.since(group.master_entity)
        if started is not None and now - started < max(group.min_run_seconds, SHARED_CHANGEOVER_S):
            action = "heat" if running == MODE_HEATING else "cool"
        elif (
            started is None
            and held is not None
            and _MODE_OF_ACTION[held] in modes
            and now - since < SHARED_CHANGEOVER_S + SHARED_MIN_OFF_S
        ):
            action = held
        if action != held:
            self._uniform_turns[group.id] = (action, now)
        return action

    def _fed_votes(
        self,
        group: CompressorGroupConfig,
        shares: list[RoomShare],
        room_states: dict[str, dict],
        rooms_config: dict[str, dict],
        settings: dict,
    ) -> list[RoomVote]:
        """What the group's rooms want from a master that is also a device of a room, after the group's own rules."""
        self._observe_master_offsets(group, room_states, rooms_config)
        wanted = self._wanted_master_action(group.id, group, room_states, rooms_config, settings)
        if wanted == "idle" and self._any_member_room_waiting(group.members, rooms_config):
            return [RoomVote(area_id="", mode=MODE_IDLE, abstain=ABSTAIN_PENDING, fed=True)]
        if group.enforce_uniform_mode:
            common = self._uniform_master_action(group, wanted, shares, room_states, rooms_config, settings)
            # The members hear of a direction only the own rooms want before one of them starts the other way
            self.compressor_manager.set_desired_action(group.id, common)
            wanted = common if wanted in _MODE_OF_ACTION else wanted
        action, wait = self.compressor_manager.delayed_action(group.id, wanted)
        if wait > 0:
            self._schedule_master_delay_refresh(group.id, wait)
        if group.enforce_uniform_mode and wanted in _MODE_OF_ACTION and action not in (wanted, "idle"):
            return []
        if action not in _MODE_OF_ACTION or not self._master_can(group.master_entity, action):
            return []
        if (
            group.enforce_uniform_mode
            and action != (self.compressor_manager.get_state(group.id) or CompressorGroupState()).master_action
            and self._uniform_switch_pending(group.id, group, action, set())
        ):
            return []
        mode = _MODE_OF_ACTION[action]
        votes = self._member_votes(group, mode, room_states, rooms_config, settings)
        if not votes and wanted == action and mode == MODE_COOLING:
            # A unit that dries needs the outdoor unit cooling (#440)
            votes = [
                RoomVote(
                    area_id=area_id,
                    mode=mode,
                    temp=room_states[area_id].get("current_temp"),
                    cool_target=room_states[area_id].get("cool_target") or room_states[area_id].get("current_temp"),
                    power_fraction=MIN_POWER_FRACTION,
                    fed=True,
                )
                for area_id, _, drying in self._member_room_wishes(group.members, room_states, rooms_config, settings)
                if drying
            ]
        if not votes and wanted != action and self._shared.arbiter.mode(group.master_entity) == mode:
            # Run-on: nobody wants it any more, the master runs on as long as its own room allows
            votes = [RoomVote(area_id="", mode=mode, power_fraction=MIN_POWER_FRACTION, fed=True)]
        return votes

    def _master_can(self, eid: str, action: str) -> bool:
        """False only for a master that says it knows neither the mode nor one that includes it."""
        state = self.hass.states.get(eid)
        modes = state.attributes.get("hvac_modes") if state is not None else None
        return not modes or modes == ["off"] or not {action, "heat_cool", "auto"}.isdisjoint(modes)

    def _bind_to_uniform_group(self, group: CompressorGroupConfig, shares: list[RoomShare]) -> dict[str, str]:
        """All in one mode: the master's own rooms wait while the group wants, or still runs, the other one (#533).

        Returns what the waiting rooms want.
        """
        waiting: dict[str, str] = {}
        if not group.enforce_uniform_mode:
            return waiting
        state = self.compressor_manager.get_state(group.id) or CompressorGroupState()
        for share in shares:
            vote = share.votes[group.master_entity]
            action = {MODE_HEATING: "heat", MODE_COOLING: "cool"}.get(vote.mode)
            if action is None:
                continue
            against = state.desired_action in _MODE_OF_ACTION and state.desired_action != action
            if against or (
                action != state.master_action
                and self._uniform_switch_pending(group.id, group, action, set(), clear=False)
            ):
                share.votes[group.master_entity] = replace(vote, mode=MODE_IDLE)
                waiting[share.area_id] = action
        return waiting

    def _show_uniform_wait(
        self, group: CompressorGroupConfig, waiting: dict[str, str], room_states: dict[str, dict]
    ) -> None:
        state = self.compressor_manager.get_state(group.id) or CompressorGroupState()
        turning_to = state.desired_action if state.desired_action in _MODE_OF_ACTION else state.master_action
        for area_id, wanted in waiting.items():
            rs = room_states[area_id]
            if rs["compressor_protection_active"] or rs["mode"] != MODE_IDLE:
                continue
            rs["compressor_protection_active"] = True
            rs["compressor_protection_reason"], rs["compressor_protection_until"] = "uniform_mode", None
            rs["uniform_group_mode"] = turning_to if turning_to in _MODE_OF_ACTION and turning_to != wanted else None

    def _group_rests_master(self, group: CompressorGroupConfig) -> bool:
        """Whether the group's off temperature (not the own room's idle action) is how the master stops."""
        if not group.rests_on_setpoint:
            return False
        state = self.hass.states.get(group.master_entity)
        modes = (state.attributes.get("hvac_modes") if state is not None else None) or ["off"]
        return "off" in modes or self._master_keeps_heat(group, group.off_temperature)

    async def _async_wake_for_fed_master(
        self, group: CompressorGroupConfig, room_states: dict[str, dict], rooms_config: dict[str, dict], mode: str
    ) -> None:
        """A ducted system needs an open zone before its master starts (#135)."""
        state = self.compressor_manager.get_state(group.id)
        action = "heat" if mode == MODE_HEATING else "cool"
        if state is not None and state.master_action not in (None, "idle"):
            return
        if group.enforce_uniform_mode and "fan_only" in UNIFORM_MODE_CONFLICTS.get(action, ()):
            return
        await self._async_wake_member_zone(group, room_states, rooms_config)

    async def _async_follow_fed_master(
        self,
        gid: str,
        group: CompressorGroupConfig,
        master_state: Any,
        rooms_config: dict[str, dict],
    ) -> None:
        """What is left to do for a master the shared device step has commanded: rest, zone, script, state."""
        outcome = self._shared.outcomes.get(group.master_entity)
        if outcome is None or not outcome.decision.send:
            return
        state = self.compressor_manager.get_state(gid)
        previous = state.master_action if state else None
        action = {MODE_HEATING: "heat", MODE_COOLING: "cool"}.get(outcome.running, "idle")
        # Only its own room without a sensor uses it: the thermostat regulates that room itself
        self_regulated = outcome.decision.reason == REASON_SELF_REGULATED
        if self_regulated:
            action = "idle"
        wanted = state.desired_action if state else None
        # A unit that cools on its own while the master only heats is not kept from anything
        needed = wanted in _MODE_OF_ACTION and self._master_can(group.master_entity, str(wanted))
        self.compressor_manager.set_held_back(gid, action == "idle" and needed)
        if action == "idle":
            busy = self_regulated or outcome.coil_dry.active or outcome.ac_dry.active or outcome.circulating
            target = self._master_target(group, action) if group.rests_on_setpoint and not busy else None
            if target is not None and not self.valve_manager.is_entity_cycling(group.master_entity):
                if not self._master_matches(master_state, target):
                    await self._async_command_master(group, master_state, target)
            await self._async_release_woken_zone(gid, rooms_config)
        if action != previous and group.action_script:
            await self._call_action_script(group, state, action)
        # The master's own rooms take its heat as well: only when they stopped too are the group's rooms the last
        heats_own = outcome.decision.mode == MODE_HEATING and action == "heat"
        self.compressor_manager.note_overheat_wish(gid, "heat" if heats_own else wanted or "idle")
        self.compressor_manager.set_master_action(gid, action)

    def _observe_master_offsets(
        self, group: CompressorGroupConfig, room_states: dict[str, dict], rooms_config: dict[str, dict]
    ) -> None:
        """Learn how much warmer the master thermostat reads than each room it heats for."""
        members = set(group.members)
        own = set(self._drivers.get(group.master_entity, ()))
        reading, action, _ = self._shared.device_state(group.master_entity, MODE_HEATING)
        for area_id, rs in room_states.items():
            devices = rooms_config.get(area_id, {}).get("devices", [])
            if area_id not in own and members & set(get_all_entity_ids(devices)):
                self.head_offsets.observe(
                    shared_offset_key(group.master_entity, area_id),
                    action,
                    reading,
                    rs.get("current_temp_raw"),
                    time.time(),
                )

    def _master_room_setpoint(self, group: CompressorGroupConfig, mode: str, votes: list[RoomVote]) -> float | None:
        eid = group.master_entity
        reading, action, setpoint = self._shared.device_state(eid, mode)
        running = SharedDeviceController.thermostat_runs(mode, reading, action, setpoint)
        value = self._master_setpoints.setpoint(eid, mode, votes, reading=reading, running=running, now=time.time())
        return value if value is not None else group.on_temperature if mode == MODE_HEATING else None

    def _master_target(
        self, group: CompressorGroupConfig, action: str, votes: Sequence[RoomVote] = ()
    ) -> tuple[str, float | None] | None:
        """State the master entity should be in for *action*: (mode or on/off, setpoint or None).

        A switch or input_boolean is on for heat and cool. A climate master gets the
        mode, heating with its on temperature or, with ``setpoint_source`` rooms, heating and
        cooling with a setpoint from what its rooms need; off sets its off temperature first, or,
        with off mode "temperature", keeps the heat mode at the off temperature (not after
        cooling). The off temperature counts only together with an on temperature.
        None when the climate master supports no fitting mode.
        """
        if group.master_domain != "climate":
            return ("off" if action == "idle" else "on", None)
        if group.setpoint_from_rooms:
            if action == "idle":
                self._master_setpoints.rest(group.master_entity, time.time())
            else:
                hvac_mode = self._resolve_master_hvac_mode(group.master_entity, action)
                room_mode = _MODE_OF_ACTION[action]
                return (hvac_mode, self._master_room_setpoint(group, room_mode, list(votes))) if hvac_mode else None
        if action == "heat":
            mode = self._resolve_master_hvac_mode(group.master_entity, "heat")
            return (mode, group.on_temperature) if mode else None
        if action == "idle":
            # Without an on temperature the off one would stay on the thermostat when heating starts
            off_temperature = group.off_temperature if group.sends_setpoint else None
            keep_heat = self._master_keeps_heat(group, off_temperature)
            mode = self._resolve_master_hvac_mode(group.master_entity, "heat" if keep_heat else "idle")
            # The off temperature is a heating setpoint: a unit that cooled is only switched off
            if not keep_heat and self._master_cooled(group):
                off_temperature = None
            return (mode, off_temperature) if mode else None
        mode = self._resolve_master_hvac_mode(group.master_entity, action)
        return (mode, None) if mode else None

    def _master_keeps_heat(self, group: CompressorGroupConfig, off_temperature: float | None) -> bool:
        """Off mode "temperature", or a thermostat without "off": idle keeps the heat mode at the off temperature.

        Only for a thermostat that takes a setpoint, and only after it last heated, or, before
        RoomMind sent it heat or cool (startup), when it sits in heat or cannot cool at all: a
        heat pump that cooled is switched off.
        """
        state = self.hass.states.get(group.master_entity)
        modes = state.attributes.get("hvac_modes", []) if state is not None else []
        if off_temperature is None or (group.off_mode != MASTER_OFF_MODE_TEMPERATURE and "off" in modes):
            return False
        if state is None or not _takes_setpoint(state) or "heat" not in modes:
            return False
        if _uniform_mode(state) in _MASTER_COOLING_MODES:
            return False
        group_state = self.compressor_manager.get_state(group.id)
        last = group_state.master_last_active if group_state is not None else None
        if last is not None:
            return last == "heat"
        if state.state == "heat":
            return True
        return not any(m in modes for m in ("cool", "heat_cool", "auto"))

    def _master_cooled(self, group: CompressorGroupConfig) -> bool:
        """Whether the master last ran cooling: sent cool last, or sits in a cooling mode."""
        group_state = self.compressor_manager.get_state(group.id)
        if group_state is not None and group_state.master_last_active == "cool":
            return True
        return _uniform_mode(self.hass.states.get(group.master_entity)) in _MASTER_COOLING_MODES

    def _master_setpoint(self, state: Any, temperature: float) -> float:
        """*temperature* (stored in °C) in HA's unit, within the master thermostat's min_temp/max_temp."""
        value = celsius_to_ha_temp(self.hass, temperature)
        for bound, pick in (("min_temp", max), ("max_temp", min)):
            try:
                value = pick(value, float(state.attributes[bound]))
            except (KeyError, TypeError, ValueError):
                pass
        return value

    def _master_matches(self, state: Any, target: tuple[str, float | None]) -> bool:
        """True when the master entity already is in *target* (a switched-off climate ignores its setpoint).

        The setpoint matches within half the thermostat's step, which rounds what it is sent.
        """
        mode, temperature = target
        if state.state != mode:
            return False
        # A thermostat without a setpoint, or one not reporting it (a range in heat_cool): resending changes nothing
        if (
            temperature is None
            or mode == "off"
            or not _takes_setpoint(state)
            or state.attributes.get("temperature") is None
        ):
            return True
        try:
            step = float(
                state.attributes.get("target_temp_step") or (1.0 if ha_temp_unit_str(self.hass) == "°F" else 0.5)
            )
            current = float(state.attributes.get("temperature"))
            return abs(current - self._master_setpoint(state, temperature)) <= max(
                MASTER_TEMPERATURE_TOLERANCE, step / 2
            )
        except (TypeError, ValueError):
            return False

    async def _async_command_master(
        self, group: CompressorGroupConfig, state: Any, target: tuple[str, float | None]
    ) -> bool:
        """Send the master entity into *target*.

        Returns False when switching it failed. A setpoint the thermostat refuses does not
        undo the switch: it is warned about once and tried again on the next change.
        """
        mode, temperature = target
        entity_id = group.master_entity
        domain = group.master_domain
        if domain != "climate":
            return await self._async_master_call(group, domain, "turn_off" if mode == "off" else "turn_on", {})
        setpoint = None if temperature is None else self._master_setpoint(state, temperature)
        needs_setpoint = temperature is not None and not self._master_matches(state, (state.state, temperature))
        if mode == "off":
            if state.state == "off":
                return True
            # The setpoint first: many thermostats take none while off
            if needs_setpoint:
                await self._async_master_call(
                    group, "climate", "set_temperature", {"temperature": setpoint}, quiet=True
                )
            return await self._async_master_call(group, "climate", "set_hvac_mode", {"hvac_mode": "off"})
        if state.state != mode and not await self._async_master_call(
            group, "climate", "set_hvac_mode", {"hvac_mode": mode}
        ):
            return False
        if setpoint is not None and (state.state != mode or needs_setpoint):
            await self._async_master_call(group, "climate", "set_temperature", {"temperature": setpoint}, quiet=True)
        _LOGGER.debug("Master '%s' (group '%s'): %s at %s", entity_id, group.name, mode, setpoint)
        return True

    async def _async_backed_off_call(self, domain: str, service: str, data: dict) -> bool:
        """Device call that waits after a failed one, same wait as the rooms' commands (#626).

        False when it waits; raises when the call fails.
        """
        entity_id = data["entity_id"]
        if command_backoff.waiting(entity_id, service, data, time.monotonic()):
            return False
        try:
            await async_device_call(self.hass, domain, service, data)
        except Exception:
            command_backoff.failed(entity_id, service, data, time.monotonic())
            raise
        command_backoff.succeeded(entity_id, service)
        return True

    async def _async_master_call(
        self, group: CompressorGroupConfig, domain: str, service: str, data: dict, *, quiet: bool = False
    ) -> bool:
        """Call one service on the master; *quiet* warns about a failure only once per group.

        False for a failed call and for one that waits after an earlier failure (#626).
        """
        try:
            if not await self._async_backed_off_call(domain, service, {"entity_id": group.master_entity, **data}):
                return False
        except Exception:  # a device's integration may raise anything from its service
            if not quiet or group.id not in self._master_setpoint_warned:
                _LOGGER.warning(
                    "Master '%s' (group '%s'): %s.%s %s failed",
                    group.master_entity,
                    group.name,
                    domain,
                    service,
                    data,
                    exc_info=True,
                )
                if quiet:
                    self._master_setpoint_warned.add(group.id)
            return False
        if quiet:
            self._master_setpoint_warned.discard(group.id)
        return True

    def _schedule_master_delay_refresh(self, group_id: str, seconds: float) -> None:
        """Refresh when a group's start delay or run-on ends, so it switches to the second."""
        if (old := self._master_delay_timers.pop(group_id, None)) is not None:
            old()

        async def _due(_now: Any) -> None:
            self._master_delay_timers.pop(group_id, None)
            await self.async_request_refresh()

        self._master_delay_timers[group_id] = async_call_later(self.hass, seconds + 0.1, _due)

    def cancel_master_delay_timers(self) -> None:
        """Stop pending start delay / run-on refreshes (unload)."""
        for cancel in self._master_delay_timers.values():
            cancel()
        self._master_delay_timers.clear()
        for cancel in self._overheat_timers.values():
            cancel()
        self._overheat_timers.clear()

    async def _call_action_script(
        self,
        group: CompressorGroupConfig,
        state: CompressorGroupState | None,
        new_action: str,
    ) -> None:
        """Call the group's action script with transition variables."""
        script_state = self.hass.states.get(group.action_script)
        if script_state is None:
            _LOGGER.warning(
                "Master group '%s': action script '%s' not found",
                group.name,
                group.action_script,
            )
            return
        try:
            await self.hass.services.async_call(
                "script",
                "turn_on",
                {
                    "entity_id": group.action_script,
                    "variables": {
                        "action": new_action,
                        "master_entity": group.master_entity,
                        "members": group.members,
                        "active_members": [eid for eid in group.members if state and eid in state.active_members],
                    },
                },
                blocking=False,
                context=make_roommind_context(),
            )
        except Exception:  # a user's script may raise anything
            _LOGGER.warning(
                "Master group '%s': action script '%s' failed",
                group.name,
                group.action_script,
                exc_info=True,
            )
