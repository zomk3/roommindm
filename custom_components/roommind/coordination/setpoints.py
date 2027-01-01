"""Device setpoints: what each device is sent and adopting a setpoint changed on the device."""

from __future__ import annotations

import logging
import time
from collections.abc import Collection
from dataclasses import replace
from functools import partial
from typing import Any

from homeassistant.core import HomeAssistant

from ..const import (
    AC_COOLING_BOOST_TARGET,
    CLIMATE_MODE_COOL_ONLY,
    CLIMATE_MODE_HEAT_ONLY,
    DAMPER_SHUT,
    DOMAIN,
    HEATING_BOOST_TARGET,
    MAX_SENSOR_STALENESS,
    MIN_POWER_FRACTION,
    MODE_COOLING,
    MODE_HEATING,
    MODE_IDLE,
    OVERRIDE_CUSTOM,
    OVERRIDE_OFF,
    is_override_active,
    is_override_off,
)
from ..control.mpc_controller import (
    MPCController,
    ac_heating_boost,
    ac_setpoint_in_head_frame,
    device_max_ha,
)
from ..control.thermal_model import RoomModelManager
from ..managers.ac_coil_dry_manager import AcCoilDryManager, CoilDryRoomResult
from ..managers.ac_dry_manager import AcDryManager, AcDryRoomResult, dry_stop_temp
from ..managers.circulation_manager import CirculationController
from ..managers.compressor_group_manager import CompressorGroupManager
from ..managers.damper_manager import DamperController
from ..managers.device_setpoint_tracker import DeviceSetpointTracker
from ..managers.heat_source_orchestrator import HeatSourcePlan
from ..managers.shared_device_arbiter import RoomVote, SharedDecision, device_drivers
from ..managers.shared_device_controller import RoomShare, SharedDeviceController, SharedOutcome, room_vote
from ..managers.valve_manager import ValveManager
from ..store import get_store
from ..utils.area_utils import entity_area_id
from ..utils.device_utils import (
    get_all_entity_ids,
    get_dampers,
    get_room_heating_system_type,
    get_setpoint_offset,
    get_trv_eids,
    shared_device_entry,
)
from ..utils.schedule_utils import (
    band_in_force,
    override_until_for_room,
    set_band_sides,
)
from ..utils.temp_utils import celsius_to_ha_temp, ha_temp_to_celsius, ha_temp_unit_str
from .overrides import _OVERRIDE_CLEARED
from .shared import _changed_age, _heating_max, _held_off_acs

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

    _async_process_ac_dry: Any
    _async_wake_for_fed_master: Any
    _bind_to_uniform_group: Any
    _circulation: CirculationController
    _dampers: DamperController
    _delivered_modes: dict[str, str]
    _fed_votes: Any
    _group_rests_master: Any
    _shared: SharedDeviceController
    _shared_changes: dict[str, tuple[str | None, dict[str, tuple[float, float]]]]
    _shared_homes: dict[str, str | None]
    _shared_shares: dict[str, RoomShare]
    _show_uniform_wait: Any
    _startup_ts: float
    coil_dry_manager: AcCoilDryManager
    compressor_manager: CompressorGroupManager
    model_manager: RoomModelManager
    outdoor_temp_effective: float | None
    previous_modes: dict[str, str]
    valve_manager: ValveManager
    _ac_dry: AcDryManager
    clear_override_seed: Any
    data: Any
    device_setpoints: DeviceSetpointTracker
    hass: HomeAssistant

    # ------------------------------------------------------------------
    # Devices serving several rooms (#276)
    # ------------------------------------------------------------------

    def _assign_shared_devices(self, rooms: dict[str, dict], settings: dict) -> dict[str, dict]:
        """Note which rooms drive which device; every room of a shared one sees the same device settings.

        Those of the room the device hangs in, else of the first room: with one entry per room a
        setpoint mode or idle action would change with the room that happens to lead.
        """
        self._shared_shares.clear()
        self._shared_homes.clear()
        self._shared_changes.clear()
        self._drivers = device_drivers(rooms) if settings.get("climate_control_active", True) else {}
        self._fed_masters = {
            group.master_entity: gid
            for gid, group in self.compressor_manager.get_groups().items()
            if group.master_domain == "climate" and group.master_entity in self._drivers
        }
        shared = {eid: areas for eid, areas in self._drivers.items() if self._is_shared(eid)}
        self._shared.prune(set(shared))
        if not shared:
            return rooms
        entries: dict[str, dict] = {}
        for eid, areas in shared.items():
            home = entity_area_id(self.hass, eid)
            self._shared_homes[eid] = home if home in areas else None
            source = rooms[home if home in areas else areas[0]]
            entries[eid] = next(d for d in source["devices"] if d.get("entity_id") == eid)
        result: dict[str, dict] = {}
        for area_id, room in rooms.items():
            devices = [shared_device_entry(d, entries.get(d.get("entity_id", ""))) for d in room.get("devices", [])]
            result[area_id] = (
                room
                if devices == room.get("devices", [])
                else {**room, "devices": devices, "heating_system_type": get_room_heating_system_type(devices)}
            )
        return result

    def _is_shared(self, eid: str) -> bool:
        """Several rooms decide on the device: they all control it, or it runs the boiler for a group's rooms."""
        return len(self._drivers.get(eid, ())) > 1 or eid in self._fed_masters

    def _shared_eids(self, area_id: str, room: dict) -> frozenset[str]:
        """The room's devices that other rooms control as well."""
        return frozenset(
            eid
            for eid in get_all_entity_ids(room.get("devices", []))
            if self._is_shared(eid) and area_id in self._drivers[eid]
        )

    def _driven_elsewhere(self, area_id: str, room: dict) -> frozenset[str]:
        """Devices this room only watches while another room controls them."""
        return frozenset(
            eid
            for eid in get_all_entity_ids(room.get("devices", []))
            if (areas := self._drivers.get(eid)) and area_id not in areas
        )

    @staticmethod
    def _without_devices(room: dict, eids: frozenset[str]) -> dict:
        if not eids:
            return room
        return {**room, "devices": [d for d in room.get("devices", []) if d.get("entity_id") not in eids]}

    def _shared_vote(self, eid: str, shared: Collection[str], *, room: dict, can_cool: bool, **kwargs: Any) -> RoomVote:
        vote = room_vote(eid, room=room, can_cool=can_cool, **kwargs)
        if self._only_feeds(eid, room):
            # Its own valve ends the heat, however long the boiler runs for the others, and asks through the group
            return replace(vote, mode=MODE_IDLE, too_warm=None, too_cold=None, self_regulated=False)
        if not can_cool and self._heats_through_own_valve(eid, room, shared):
            # A boiler cannot overheat a room whose valve is closed; a unit that also cools may blow into it
            return replace(vote, too_warm=None)
        return vote

    def _only_feeds(self, eid: str, room: dict) -> bool:
        """The room's thermostat runs the boiler, but the heat comes through a group unit of the room."""
        group = self.compressor_manager.get_groups().get(self._fed_masters.get(eid, ""))
        return group is not None and bool(set(group.members) & set(get_all_entity_ids(room.get("devices", []))))

    @staticmethod
    def _heats_through_own_valve(eid: str, room: dict, shared: Collection[str]) -> bool:
        """Closed radiator valves of its own keep the heat of a shared boiler out (#722).

        Not with a damper (the device blows into the room), nor when the room chooses between
        its heat sources: there the radiator is a second one next to the ducts.
        """
        devices = room.get("devices", [])
        return (
            any(e not in shared for e in get_trv_eids(devices))
            and not get_dampers(devices, eid)
            and not room.get("heat_source_orchestration", False)
        )

    def _shared_coil_drying(self, eids: frozenset[str]) -> bool:
        return any(o.coil_dry.skip_ekf_training for eid in eids if (o := self._shared.outcomes.get(eid)))

    def _shared_air_drying(self, eids: frozenset[str], delivered_mode: str) -> bool:
        return any(
            o.circulating or o.ac_dry.active or (o.ac_dry.settling and delivered_mode == MODE_IDLE)
            for eid in eids
            if (o := self._shared.outcomes.get(eid))
        )

    def _make_shared_controller(self, device_room: dict, settings: dict, **kwargs: Any) -> MPCController:
        return MPCController(
            self.hass,
            device_room,
            model_manager=self.model_manager,
            outdoor_temp=self.outdoor_temp_effective,
            settings=settings,
            heating_system_type=get_room_heating_system_type(device_room["devices"]),
            device_setpoints=self.device_setpoints,
            **kwargs,
        )

    async def _async_dry_shared_coil(
        self,
        eid: str,
        device_room: dict,
        settings: dict,
        decision: SharedDecision,
        *,
        forced_on: set[str],
        conflicts: frozenset[str],
        exclude: set[str],
        group_rests: bool,
    ) -> CoilDryRoomResult:
        """Coil drying once for the device, not once per room: an idle room would end the others' run."""
        held_off = {
            e
            for share in self._shared_shares.values()
            if decision.force_off and eid in share.votes
            for e in _held_off_acs(share.room)
        }
        return await self.coil_dry_manager.async_process_room(
            area_id=eid,
            room=device_room,
            settings=settings,
            mode=decision.mode,
            commandable=True,
            compressor_forced_on=forced_on,
            compressor_forced_off=set(),
            exclude_eids=exclude | held_off,
            force_off=decision.force_off,
            can_activate=self.compressor_manager.check_can_activate,
            group_conflicts={eid: conflicts} if conflicts else {},
            drying_eids={eid} if self._ac_dry.is_running(eid) else set(),
            # The group stops its main device its own way
            stays_off_eids={eid} if group_rests else set(),
        )

    async def _async_dry_shared_air(
        self,
        eid: str,
        device: dict,
        voting: list[RoomShare],
        settings: dict,
        decision: SharedDecision,
        *,
        forced_on: set[str],
        blocked: set[str],
    ) -> AcDryRoomResult:
        """Dry for the most humid room, down to the point where the first of all rooms gets too cool."""
        shares = voting or [s for s in self._shared_shares.values() if eid in s.votes]
        if not shares:
            return AcDryRoomResult()
        humid = next(
            (
                s
                for s in shares
                if s.too_humid and s.room.get("ac_dry_enabled", True) and not self._shared.cut_off(s.room, eid)
            ),
            None,
        )
        # Dry enough now: the room the run began for says when it may end
        limited = [s for s in shares if s.room.get("humidity_max") and s.room.get("ac_dry_enabled", True)]
        began = next((s for s in shares if s.area_id == self._shared.dry_lead.get(eid)), None)
        lead = humid or began or (limited or shares)[0]
        if humid is not None:
            self._shared.dry_lead[eid] = humid.area_id
        margins = []
        for share in shares:
            heat = share.controller.direct_target(MODE_HEATING, share.targets.heat) if share.targets.heat else None
            stop = dry_stop_temp(heat, share.targets.cool, share.room.get("climate_mode", "auto"))
            if share.temp is not None and stop is not None:
                margins.append((share.temp - stop, share.temp, stop))
        coolest = min(margins, default=None)
        result: AcDryRoomResult = await self._async_process_ac_dry(
            eid,
            {**lead.room, "devices": [device]},
            settings,
            lead.controller,
            lead.targets,
            mode=decision.mode,
            too_humid=humid is not None,
            has_external_sensor=lead.has_sensor,
            climate_active=True,
            waiting_for_data=False,
            window_open=decision.window_open,
            force_off=decision.force_off,
            current_temp=coolest[1] if coolest else None,
            compressor_forced_on=forced_on,
            blocked_eids=blocked,
            stop_temp=coolest[2] if coolest else None,
        )
        return result

    async def _async_control_shared_devices(
        self, room_states: dict[str, dict], rooms: dict[str, dict], settings: dict
    ) -> None:
        """One command per shared device from what all its rooms want, then the rooms' states follow it."""
        store = self.hass.data[DOMAIN]["store"]
        for eid, areas in self._drivers.items():
            if not self._is_shared(eid):
                continue
            shares = [s for a in areas if a in room_states and (s := self._shared_shares.get(a)) and eid in s.votes]
            missing = {
                a: get_dampers(room.get("devices", []), eid)
                for a in areas
                if a not in room_states and (room := store.get_room(a)) is not None
            }
            cycling = self.valve_manager.is_entity_cycling(eid)
            group = self.compressor_manager.get_groups().get(self._fed_masters.get(eid, ""))
            fed, wake = None, None
            turned: dict[str, str] = {}
            if group is not None:
                fed = self._fed_votes(group, shares, room_states, rooms, settings)
                turned = self._bind_to_uniform_group(group, shares)
                wake = partial(self._async_wake_for_fed_master, group, room_states, rooms)
            try:
                outcome = await self._shared.async_run(
                    eid,
                    shares,
                    missing,
                    settings,
                    outdoor_heating_max=_heating_max(settings),
                    startup_ts=self._startup_ts,
                    starting_up=time.monotonic() - self._startup_ts < MAX_SENSOR_STALENESS,
                    exclude=cycling,
                    fed=fed,
                    group=group,
                    group_rests=group is not None and self._group_rests_master(group),
                    before_start=wake,
                )
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Shared device '%s': control failed, skipping", eid)
                continue
            if outcome is None:
                continue
            try:
                self._follow_shared_device(eid, shares, outcome, room_states)
                if group is not None:
                    self._show_uniform_wait(group, turned, room_states)
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Shared device '%s': room states not updated", eid)
        await self._async_settle_dampers(store)
        await self._async_settle_circulation(store)

    async def _async_settle_circulation(self, store: Any) -> None:
        """Stop fans of devices that no longer serve several rooms and remember the running ones."""
        shared = {eid for eid in self._drivers if self._is_shared(eid)}
        await self._circulation.async_release(set(self._drivers), shared, time.time())
        if self._circulation.dirty:
            await store.async_save_settings({"circulating_devices": self._circulation.get_state()})
            self._circulation.dirty = False

    def dampers_diagnostics(self) -> dict[str, dict[str, Any]]:
        return self._dampers.diagnostics()

    async def async_release_shared(self) -> None:
        """Without RoomMind nobody opens a closed damper or stops the fan; a reload goes on from there."""
        await self._circulation.async_release(set(), set(), time.time())
        await self._dampers.async_release(set(), time.time())

    async def _async_settle_dampers(self, store: Any) -> None:
        """Open the dampers no shared device uses any more and remember the closed ones."""
        used = {
            damper
            for eid, areas in self._drivers.items()
            if self._is_shared(eid)
            for area_id in areas
            for damper in get_dampers((store.get_room(area_id) or {}).get("devices", []), eid)
        }
        try:
            await self._dampers.async_release(used, time.time())
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Opening released dampers failed", exc_info=True)
        if self._dampers.dirty:
            await store.async_save_settings({"held_dampers": self._dampers.get_state()})
            self._dampers.dirty = False

    def _follow_shared_device(
        self, eid: str, shares: list[RoomShare], outcome: SharedOutcome, room_states: dict[str, dict]
    ) -> None:
        if outcome.decision.mode == MODE_HEATING and eid not in {
            e for s in shares for e in s.room.get("valve_protection_exclude", [])
        }:
            self.valve_manager.record_heating([e for e in [eid] if e in get_trv_eids(shares[0].room["devices"])])
        for share in shares:
            self._show_shared_device(room_states[share.area_id], share, eid, outcome)

    def _show_shared_device(self, rs: dict, share: RoomShare, eid: str, outcome: SharedOutcome) -> None:
        """Bring a room's live state in line with what its shared device does."""
        vote = share.votes[eid]
        decision = outcome.decision
        only_shared = all(e in share.votes for e in get_all_entity_ids(share.room.get("devices", [])))
        shut = outcome.openings.get(share.area_id, 1.0) < DAMPER_SHUT
        running: str | None = MODE_IDLE if shut else outcome.running
        served = not shut and decision.mode != MODE_IDLE
        served = served and (vote.mode == decision.mode or decision.lead == share.area_id)
        if not served:
            rs.setdefault("shared_idle_devices", []).append(eid)
        if only_shared:
            rs["commanded_mode"] = decision.mode if served else MODE_IDLE
        if (
            share.has_sensor
            and (only_shared or rs["mode"] == MODE_IDLE)
            and not self._only_feeds(eid, share.room)
            and not (running == MODE_HEATING and self._heats_through_own_valve(eid, share.room, set(share.votes)))
        ):
            rs["mode"] = running
            power = decision.power_fraction if decision.mode != MODE_IDLE else MIN_POWER_FRACTION
            rs["heating_power"] = round(power * 100) if running != MODE_IDLE else 0
            rs["device_setpoint"] = self._shown_setpoint(eid) if running != MODE_IDLE else None
        if rs.get("preheat") and decision.mode != rs["preheat"]["mode"]:
            rs["preheat"] = None
        if outcome.protection is not None and not rs["compressor_protection_active"] and vote.abstain is None:
            rs["compressor_protection_active"] = True
            rs["compressor_protection_reason"], rs["compressor_protection_until"] = outcome.protection
        if outcome.wanted is not None and vote.mode == outcome.wanted:
            # Held by its group's common mode: the wish still counts for turning the group (#533)
            rs["group_wanted_mode"] = outcome.wanted
            wanted = "heat" if outcome.wanted == MODE_HEATING else "cool"
            running = self.compressor_manager.group_mode(eid, resting=False)
            rs["uniform_group_mode"] = None if running == wanted else running
        if outcome.setback is not None and rs.get("setback") is None:
            rs["setback"] = outcome.setback
        if outcome.coil_dry.active:
            rs["coil_dry_active"] = True
            rs["coil_dry_phase"] = outcome.coil_dry.phase
            rs["coil_dry_until"] = outcome.coil_dry.until
            rs["coil_dry_entities"] = sorted({*rs["coil_dry_entities"], eid})
        if outcome.ac_dry.active:
            rs["ac_dry_active"] = True
            rs["ac_dry_entities"] = sorted({*rs["ac_dry_entities"], eid})

    def previous_delivered_mode(self, area_id: str) -> str:
        """What the room got last cycle: from its shared device, else its own mode."""
        return self._delivered_modes.get(area_id) or self.previous_modes.get(area_id, MODE_IDLE)

    def shared_devices_live(self) -> list[dict[str, Any]]:
        """The devices serving several rooms: what they do, for whom, and what every room wants (#276)."""
        return [
            {
                "entity_id": eid,
                "mode": outcome.running,
                "reason": outcome.decision.reason,
                "lead": outcome.lead,
                "blocker": outcome.decision.blocker,
                "blocked_mode": outcome.decision.blocked_mode,
                "circulating": outcome.circulating,
                "rooms": [
                    {
                        "area_id": vote.area_id,
                        "mode": vote.mode,
                        "abstain": vote.abstain,
                        "temp": vote.temp,
                        "heat_target": vote.heat_target,
                        "cool_target": vote.cool_target,
                        "opening": outcome.openings.get(vote.area_id),
                    }
                    for vote in outcome.votes
                    if vote.area_id
                ],
            }
            for eid, outcome in sorted(self._shared.outcomes.items())
        ]

    def _shown_setpoint(self, eid: str) -> float | None:
        """The setpoint a device shows for the side it works on (°C)."""
        state = self.hass.states.get(eid)
        if state is None:
            return None
        side = "target_temp_low" if self._shared.arbiter.mode(eid) == MODE_HEATING else "target_temp_high"
        value = state.attributes.get("temperature")
        value = state.attributes.get(side) if value is None else value
        try:
            return round(ha_temp_to_celsius(self.hass, float(value)), 1) if value is not None else None
        except (TypeError, ValueError):
            return None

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
        live = ((self.data or {}).get("rooms") or {}).get(area_id) or {}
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
            shared = eid in self._shared_homes
            if shared and eid in self._shared_changes:
                switch, changes = self._shared_changes[eid]
            else:
                switch = self.device_setpoints.observe_mode(eid, state.state, _changed_age(state))
                changes = self.device_setpoints.observe(
                    eid,
                    state.state,
                    # A boost shows the model's own maximum, below a max_temp that is only HA's default (#687)
                    {**state.attributes, "max_temp": device_max_ha(self.hass, state)},
                    *self._setpoint_tolerances(state),
                    narrower_range=device.get("type") == "ac",
                )
                if shared:
                    self._shared_changes[eid] = (switch, changes)
            if switch == "off" and device.get("type") == "ac":
                switched_off.append(eid)
            elif switch == "on":
                switched_on.append(eid)
            running = running or state.state != "off"
            if shared and not self._takes_shared_setpoint(eid, area_id):
                continue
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
                    value = ha_temp_to_celsius(self.hass, after) - taken
                    led = self._shared.outcomes.get(eid)
                    in_force = band_in_force(room, live)[0 if side == "heat" else 1]
                    if led is not None and led.boiler_setpoint is not None and in_force is not None:
                        # The thermostat shows what the group's rooms need: only how far it was turned means this room
                        value = in_force + ha_temp_to_celsius(self.hass, after) - ha_temp_to_celsius(self.hass, before)
                    chosen[side] = (size, value)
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

    def _takes_shared_setpoint(self, eid: str, area_id: str) -> bool:
        """Whether a setpoint turned on a shared device means this room: the one it hangs in, if that follows it."""
        home = self._shared_homes.get(eid)
        if home is None or home == area_id:
            return True
        room = self.hass.data[DOMAIN]["store"].get_room(home) or {}
        return not room.get("follow_device_setpoint", False)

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
        limit = device_max_ha(self.hass, state) if offset > 0 else state.attributes.get("min_temp")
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
            boost = device_max = device_max_temp if device_max_temp is not None else HEATING_BOOST_TARGET
            cap = boost_caps[0]
        else:
            boost = ac_heating_boost(ac_device_max_temp)
            cap = boost_caps[1]
            device_max = ac_device_max_temp if ac_device_max_temp is not None else boost
        sp = round(current_temp + cmd.power_fraction * (boost - current_temp), 1)
        sp = max(target_temp, sp)
        sp = min(boost, sp)
        if cmd.device_type == "ac" and ac_boosts and cmd.entity_id in ac_boosts:
            sp = min(sp, target_temp + ac_boosts[cmd.entity_id])
        shift = 0.0
        if cmd.device_type == "ac" and head_offsets:
            shift = head_offsets.get(cmd.entity_id, 0.0)
            sp = min(device_max, round(ac_setpoint_in_head_frame(sp, shift, target_temp), 1))
        return _within_boost_cap(sp, cap, target_temp + shift, device_max)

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
                boost = ac_heating_boost(ac_device_max_temp)
            if not has_thermostats and not has_acs:
                return None
            sp = round(current_temp + power_fraction * (boost - current_temp), 1)
            sp = max(target_temp, sp)
            sp = min(boost, sp)
            if has_thermostats:
                return _within_boost_cap(sp, boost_caps[0], target_temp, boost)
            if ac_boost is not None:
                sp = min(sp, target_temp + ac_boost)
            device_max = ac_device_max_temp if ac_device_max_temp is not None else boost
            sp = min(device_max, round(ac_setpoint_in_head_frame(sp, head_offset, target_temp), 1))
            return _within_boost_cap(sp, boost_caps[1], target_temp + head_offset, device_max)

        if mode == MODE_COOLING and has_acs:
            boost = device_min_temp if device_min_temp is not None else AC_COOLING_BOOST_TARGET
            sp = round(current_temp - power_fraction * (current_temp - boost), 1)
            sp = max(boost, sp)
            sp = min(target_temp, sp)
            if ac_boost is not None:
                sp = max(sp, target_temp - ac_boost)
            return max(boost, round(sp + head_offset, 1))

        return None
