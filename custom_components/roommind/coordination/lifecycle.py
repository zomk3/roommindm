"""Rooms coming and going: adding their entities, switching off, resting, deleting and cleaning up."""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING, Any, cast

from homeassistant.core import HomeAssistant

from ..const import (
    DOMAIN,
    TargetTemps,
)
from ..control.direct_valve import (
    async_release_valve,
)
from ..control.mpc_controller import (
    async_idle_device,
)
from ..control.thermal_model import RoomModelManager
from ..coordination.shared import has_air_quality_sensor
from ..entity import async_remove_room_device, async_remove_stale_room_devices, async_update_room_device_name
from ..managers.ac_coil_dry_manager import AcCoilDryManager
from ..managers.ac_dry_manager import AcDryManager
from ..managers.air_quality_manager import AirQualityTracker
from ..managers.compressor_group_manager import (
    CompressorGroupManager,
)
from ..managers.cooling_interlock import CoolingInterlock
from ..managers.cover_orchestrator import CoverOrchestrator
from ..managers.dehumidifier_manager import DehumidifierManager
from ..managers.ekf_training_manager import EkfTrainingManager
from ..managers.external_heat_manager import ExternalHeatManager
from ..managers.heating_fault_manager import HeatingFaultManager
from ..managers.humidity_manager import (
    HumidityTracker,
)
from ..managers.mold_manager import MoldManager
from ..managers.recent_temps import RecentTemps
from ..managers.residual_heat_tracker import (
    AcReboundTracker,
    AfterglowReading,
    ResidualHeatLearner,
    ResidualHeatTracker,
)
from ..managers.room_fan_manager import RoomFanTracker
from ..managers.solar_sensor_manager import RoomSolar
from ..managers.window_manager import WindowManager
from ..store import get_store
from ..utils.area_utils import REST_SWITCHED_OFF, rooms_with_area
from ..utils.device_utils import (
    get_all_entity_ids,
    get_valve_entities,
)
from ..utils.history_store import HistoryStore

if TYPE_CHECKING:
    from ..coordinator import RoomMindCoordinator

from ..control.mpc_controller import command_backoff

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


# Per-room entity unique_id suffixes (uid = ``{DOMAIN}_{area_id}{suffix}``).
# All suffixes end differently, so a given uid maps to exactly one
# (area_id, suffix) pair — enabling unambiguous exact matching.
ROOM_ENTITY_SUFFIXES = (
    "_climate",
    "_target_temp",
    "_mode",
    "_override",
    "_climate_control",
    "_cover_auto",
    "_cover_paused",
    "_air_quality",
)


# Suffixes only valid when the room has covers configured.
COVER_ENTITY_SUFFIXES = ("_cover_auto", "_cover_paused")


# Suffixes only valid when the room has a CO2 or VOC sensor (#267).
AIR_QUALITY_ENTITY_SUFFIXES = ("_air_quality",)


def _match_room_entity(parts: str, rooms: dict) -> tuple[str, str] | None:
    """Match ``parts`` (a uid without the ``{DOMAIN}_`` prefix) to an owning room.

    Returns ``(area_id, suffix)`` when ``parts`` equals ``{area_id}{suffix}`` for
    an existing room and a known per-room suffix, else ``None``.

    Uses exact matching rather than prefix ``startswith`` so a shorter area_id
    (e.g. ``bedroom``) never falsely claims a longer room's entity
    (``bedroom_2_l_override``). (#340)
    """
    for area_id in rooms:
        for suffix in ROOM_ENTITY_SUFFIXES:
            if parts == f"{area_id}{suffix}":
                return area_id, suffix
    return None


class RoomLifecycleMixin:
    """Rooms coming and going: adding their entities, switching off, resting, deleting and cleaning up. Part of RoomMindCoordinator."""

    _delivered_modes: dict[str, str]
    _ac_dry: AcDryManager
    _afterglow_reading: AfterglowReading
    _air_quality: AirQualityTracker
    _block_temp_warned: set[tuple[str, str, str]]
    _cooling_interlock: CoolingInterlock
    _cover_orchestrator: CoverOrchestrator
    _dehumidifier_manager: DehumidifierManager
    _deleted_rooms_to_switch_off: dict[str, tuple[list[dict], TargetTemps]]
    _ekf_training: EkfTrainingManager
    _had_valid_temp: set[str]
    _heating_faults: HeatingFaultManager
    _humidity: HumidityTracker
    _idle_since: dict[str, float]
    _heat_stopped_at: dict[str, float]
    _heat_run_target: dict[str, float]
    _last_run_pf: dict[str, float]
    _mode_seeded: set[str]
    _outdoor_pause_shown: dict[str, str]
    _model_inputs: dict[str, dict[str, float]]
    _mold_manager: MoldManager
    _override_seeded_at: dict[str, float]
    _pending_predictions: dict[str, float]
    _residual_learner: ResidualHeatLearner
    _room_fan: RoomFanTracker
    _room_solar: dict[str, RoomSolar]
    _rooms_switched_off: set[str]
    _rooms_to_switch_off: set[str]
    _startup_guard_warned: set[str]
    air_quality_entity_areas: set[str]
    async_add_binary_sensor_entities: Any
    async_add_climate_entities: Any
    async_add_entities: Any
    async_add_switch_entities: Any
    async_request_refresh: Callable[[], Coroutine[Any, Any, None]]
    binary_sensor_entity_areas: set[str]
    climate_control_switch_areas: set[str]
    climate_entity_areas: set[str]
    coil_dry_manager: AcCoilDryManager
    compressor_manager: CompressorGroupManager
    entry: Any
    hass: HomeAssistant
    heat_source_states: dict[str, str]
    history_store: HistoryStore | None
    last_valid_temps: dict[str, tuple[float, float]]
    mode_on_since: dict[str, float]
    model_manager: RoomModelManager
    previous_modes: dict[str, str]
    rebound_tracker: AcReboundTracker
    recent_temps: RecentTemps
    residual_tracker: ResidualHeatTracker
    rooms: dict
    sensor_entity_areas: set[str]
    switch_entity_areas: set[str]
    window_manager: WindowManager
    external_heat_manager: ExternalHeatManager

    async def async_room_added(self, *rooms: dict) -> None:
        """Create entity platform entities for newly added/updated rooms and refresh data."""
        for room in rooms:
            self._add_room_entities(room)
        await self.async_request_refresh()

    def _add_room_entities(self, room: dict) -> None:
        coordinator = cast("RoomMindCoordinator", self)  # the entities take the whole coordinator
        area_id = room["area_id"]
        has_covers = bool(room.get("covers"))

        if area_id not in self.sensor_entity_areas and hasattr(self, "async_add_entities") and self.async_add_entities:
            from ..sensor import _create_room_entities

            entities = _create_room_entities(coordinator, area_id)
            self.async_add_entities(entities)
            self.sensor_entity_areas.add(area_id)

        # Climate entities (override control): always create
        if (
            area_id not in self.climate_entity_areas
            and hasattr(self, "async_add_climate_entities")
            and self.async_add_climate_entities
        ):
            from ..climate import _create_room_climates

            self.async_add_climate_entities(_create_room_climates(coordinator, area_id))
            self.climate_entity_areas.add(area_id)

        if (
            area_id not in self.climate_control_switch_areas
            and hasattr(self, "async_add_switch_entities")
            and self.async_add_switch_entities
        ):
            from ..switch import RoomMindClimateControlSwitch

            self.async_add_switch_entities([RoomMindClimateControlSwitch(coordinator, area_id)])
            self.climate_control_switch_areas.add(area_id)

        # Cover entities: only create when covers are configured.
        # Not removed on save — cleanup_orphaned_entities() handles that at startup
        # so brief config changes don't break user automations.
        if has_covers:
            if (
                area_id not in self.switch_entity_areas
                and hasattr(self, "async_add_switch_entities")
                and self.async_add_switch_entities
            ):
                from ..switch import _create_room_switches

                self.async_add_switch_entities(_create_room_switches(coordinator, area_id))
                self.switch_entity_areas.add(area_id)
            if (
                area_id not in self.binary_sensor_entity_areas
                and hasattr(self, "async_add_binary_sensor_entities")
                and self.async_add_binary_sensor_entities
            ):
                from ..binary_sensor import _create_room_binary_sensors

                self.async_add_binary_sensor_entities(_create_room_binary_sensors(coordinator, area_id))
                self.binary_sensor_entity_areas.add(area_id)

        # Not removed on save either, like the cover entities
        if (
            has_air_quality_sensor(room)
            and area_id not in self.air_quality_entity_areas
            and self.async_add_binary_sensor_entities
        ):
            from ..binary_sensor import RoomMindAirQualitySensor

            self.async_add_binary_sensor_entities([RoomMindAirQualitySensor(coordinator, area_id)])
            self.air_quality_entity_areas.add(area_id)

        # A changed display name renames the room's device and with it every entity's name
        async_update_room_device_name(self.hass, area_id)

    async def async_turn_room_off(self, area_id: str) -> None:
        """Stop controlling the room and have the next cycle switch its devices off (room climate entity off).

        Off is sent from the cycle, where the targets for the idle fallback setpoint are known.
        A cycle already running on an older snapshot leaves the request to the next one.
        """
        store = get_store(self.hass)
        await store.async_update_room(area_id, {"climate_control_enabled": False})
        self._rooms_to_switch_off.add(area_id)
        await self.async_request_refresh()

    def _take_room_switch_off(self, area_id: str, climate_active: bool) -> bool:
        """Return True when this cycle switches the room off; keep the request for a cycle on a stale snapshot."""
        if climate_active:
            current = get_store(self.hass).get_room(area_id) or {}
            if not current.get("climate_control_enabled", True):
                # Switched off after this cycle took its snapshot: the next cycle sends it
                return False
        self._rooms_to_switch_off.discard(area_id)
        return not climate_active

    async def _async_switch_devices_off(self, area_id: str, devices: list[dict], targets: TargetTemps) -> None:
        for entity_id in get_all_entity_ids(devices):
            # Sent once, no later cycle sends it again: it does not wait for an earlier failure (#626)
            command_backoff.forget(entity_id)
            try:
                await async_idle_device(self.hass, entity_id, devices, area_id=area_id, targets=targets, force_off=True)
            except Exception:  # a device's integration may raise anything from its service
                _LOGGER.warning("Room '%s': switching '%s' off failed", area_id, entity_id, exc_info=True)
                continue
            # Control stays off, so no later cycle reports this member to its compressor group
            self.compressor_manager.update_member(entity_id, False)

    async def _async_release_valves(
        self, area_id: str, devices: list[dict], *, hand_back: bool = True, once: bool = False
    ) -> None:
        """Hand every valve RoomMind pins in this room back to its TRV (#413); ``once``: sent only this time (#626)."""
        for entity_id, valve in get_valve_entities(devices).items():
            try:
                await async_release_valve(
                    self.hass,
                    entity_id,
                    valve.opening,
                    valve.closing,
                    area_id=area_id,
                    hand_back=hand_back,
                    idle_opening=valve.idle_opening,
                    once=once,
                )
            except Exception:  # a device's integration may raise anything from its service
                _LOGGER.warning("Room '%s': releasing the valve of '%s' failed", area_id, entity_id, exc_info=True)

    async def async_room_removed(self, area_id: str) -> None:
        """Remove a deleted room's entities, run state, model and history, then refresh."""
        await self._mold_manager.async_dismiss_room(area_id)
        await self._dehumidifier_manager.remove_room(area_id)
        self._forget_room(area_id)
        self.model_manager.remove_room(area_id)
        if self.history_store:
            await self.hass.async_add_executor_job(self.history_store.remove_room, area_id)
        await self.async_request_refresh()

    async def async_room_paused(self, area_id: str) -> None:
        """Let a room whose area was deleted rest: entities and run state go, model and history stay (#494).

        The next cycle switches its devices off. No refresh now: it would reach the removed
        entities before HA has taken them down.
        """
        await self._dehumidifier_manager.remove_room(area_id)
        self._forget_room(area_id)

    def _room_still_runs(self, area_id: str) -> bool:
        """Whether a room just processed still has its area and its stored config.

        A pause or delete while the room awaited a device already dropped its run state; what
        the rest of its processing wrote back goes again, a deleted room's model with it.
        """
        store = get_store(self.hass)
        if store.get_room(area_id) is None:
            self._forget_room(area_id)
            self.model_manager.remove_room(area_id)
            return False
        if not rooms_with_area(self.hass, {area_id: {}}):
            self._forget_room(area_id)
            return False
        return True

    async def _async_switch_resting_rooms_off(
        self, stored_rooms: dict[str, dict], running: dict[str, dict], settings: dict
    ) -> None:
        """Switch the devices of a room that started resting off once (#494).

        As the room climate entity's off does: a TRV left at the proportional boost would heat
        on by itself. Inside the cycle, so no cycle running at the same time sends after it.
        Devices a running room drives stay with it. Climate control off sends nothing (#36) and
        leaves the room for the cycle after it is on again. Marked in the store, so a restart does
        not switch them off again; a room running again loses the mark (its area may have come
        back without an event, e.g. a restored backup).
        """
        for area_id, room in stored_rooms.items():
            if area_id in running:
                if room.get(REST_SWITCHED_OFF):
                    await self._async_mark_rest_switched_off(area_id, False)
                continue
            if room.get(REST_SWITCHED_OFF):
                continue
            if not (settings.get("climate_control_active", True) and room.get("climate_control_enabled", True)):
                continue
            driven = {eid for other in running.values() for eid in get_all_entity_ids(other.get("devices", []))}
            devices = [d for d in room.get("devices", []) if d.get("entity_id") not in driven]
            live = (self.rooms or {}).get(area_id, {})
            targets = TargetTemps(heat=live.get("heat_target"), cool=live.get("cool_target"))
            await self._async_switch_devices_off(area_id, devices, targets)
            await self._async_release_valves(area_id, devices, hand_back=False, once=True)
            await self._async_mark_rest_switched_off(area_id, True)

    def note_room_deleted(self, area_id: str, room: dict) -> bool:
        """Remember a room deleted in the panel, so the next cycle switches its devices off.

        Returns False when RoomMind did not drive them (resting room already off, control off,
        outdoor area), then nothing is sent. Not now: a cycle running at the same time could
        still send the room's last command after it.
        """
        if room.get(REST_SWITCHED_OFF) or room.get("is_outdoor") or not room.get("climate_control_enabled", True):
            return False
        live = (self.rooms or {}).get(area_id, {})
        targets = TargetTemps(heat=live.get("heat_target"), cool=live.get("cool_target"))
        self._deleted_rooms_to_switch_off[area_id] = (room.get("devices", []), targets)
        return True

    async def _async_switch_deleted_rooms_off(self, settings: dict) -> None:
        """Switch the devices of rooms deleted since the last cycle off, as resting does (#494).

        Global climate control off drops them unsent (#36): turning it on later must not reach
        devices no room is configured for anymore. A room created again meanwhile keeps its devices.
        Against the live store, not the cycle's snapshot: a delete while the cycle awaited the
        forecast would still find the room there and skip it.
        """
        if not self._deleted_rooms_to_switch_off:
            return
        pending, self._deleted_rooms_to_switch_off = self._deleted_rooms_to_switch_off, {}
        if not settings.get("climate_control_active", True):
            return
        running = rooms_with_area(self.hass, get_store(self.hass).get_rooms())
        driven = {eid for other in running.values() for eid in get_all_entity_ids(other.get("devices", []))}
        for area_id, (devices, targets) in pending.items():
            if area_id in running:
                continue
            own = [d for d in devices if d.get("entity_id") not in driven]
            await self._async_switch_devices_off(area_id, own, targets)
            await self._async_release_valves(area_id, own, hand_back=False, once=True)

    async def _async_mark_rest_switched_off(self, area_id: str, value: bool) -> None:
        try:
            await get_store(self.hass).async_update_room(area_id, {REST_SWITCHED_OFF: value})
        except KeyError:
            pass  # deleted in the settings panel meanwhile

    def _forget_room(self, area_id: str) -> None:
        """Drop a room's entities and in-memory run state."""
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(self.hass)

        # Remove entities owned by exactly this area. Exact-match the known
        # per-room suffixes so a shorter area_id (e.g. `bedroom`) does not also
        # remove a longer room's entities (`bedroom_2_l_*`). (#340)
        owned_uids = {f"{DOMAIN}_{area_id}{suffix}" for suffix in ROOM_ENTITY_SUFFIXES}
        entries_to_remove = [
            entity_entry.entity_id
            for entity_entry in er.async_entries_for_config_entry(registry, self.entry.entry_id)
            if isinstance(entity_entry.unique_id, str) and entity_entry.unique_id in owned_uids
        ]

        for entity_id in entries_to_remove:
            registry.async_remove(entity_id)
        async_remove_room_device(self.hass, area_id)

        # Clean up in-memory state
        self.window_manager.remove_room(area_id)
        self.external_heat_manager.remove_room(area_id)
        self.previous_modes.pop(area_id, None)
        self._delivered_modes.pop(area_id, None)
        self._override_seeded_at.pop(area_id, None)
        self._rooms_to_switch_off.discard(area_id)
        self._rooms_switched_off.discard(area_id)
        self.last_valid_temps.pop(area_id, None)
        self.recent_temps.forget(area_id)
        self._had_valid_temp.discard(area_id)
        self._startup_guard_warned.discard(area_id)
        self._block_temp_warned = {k for k in self._block_temp_warned if k[0] != area_id}
        self._ekf_training.remove_room(area_id)
        self._pending_predictions.pop(area_id, None)
        self._model_inputs.pop(area_id, None)
        self.residual_tracker.remove_room(area_id)
        self._afterglow_reading.remove_room(area_id)
        self._residual_learner.remove_room(area_id)
        self._heating_faults.remove_room(area_id)
        self.rebound_tracker.remove_room(area_id)
        self._cover_orchestrator.remove_room(area_id)
        self.sensor_entity_areas.discard(area_id)
        self.mode_on_since.pop(area_id, None)
        self._idle_since.pop(area_id, None)
        self._heat_stopped_at.pop(area_id, None)
        self._heat_run_target.pop(area_id, None)
        self._last_run_pf.pop(area_id, None)
        self._mode_seeded.discard(area_id)
        self._outdoor_pause_shown.pop(area_id, None)
        self.switch_entity_areas.discard(area_id)
        self.climate_control_switch_areas.discard(area_id)
        self.binary_sensor_entity_areas.discard(area_id)
        self.air_quality_entity_areas.discard(area_id)
        self._air_quality.remove_room(area_id)
        self._humidity.remove_room(area_id)
        self._room_fan.remove_room(area_id)
        self.climate_entity_areas.discard(area_id)
        self.heat_source_states.pop(area_id, None)
        self.coil_dry_manager.remove_room(area_id)
        self._cooling_interlock.remove_room(area_id)
        self._room_solar.pop(area_id, None)
        self._ac_dry.remove_room(area_id)
        self._mold_manager.remove_room(area_id)

    def cleanup_orphaned_entities(self) -> None:
        """Remove entities that no longer match any registered entity type.

        Called at startup to clean up entities from removed features.
        """
        from homeassistant.helpers import entity_registry as er

        store = get_store(self.hass)
        rooms = store.get_rooms()
        registry = er.async_get(self.hass)

        # Global entities (not per-room) that should never be cleaned up
        global_uids = {f"{DOMAIN}_vacation", f"{DOMAIN}_climate_control"}

        to_remove: list[str] = []
        # Only this entry's entities: foreign platforms (e.g. input_boolean helpers) can share the roommind_ prefix (#433).
        for entity_entry in er.async_entries_for_config_entry(registry, self.entry.entry_id):
            uid = entity_entry.unique_id
            if not isinstance(uid, str) or not uid.startswith(f"{DOMAIN}_"):
                continue
            if uid in global_uids:
                continue

            # Match uid to an owning room via exact suffix matching (#340).
            parts = uid.removeprefix(f"{DOMAIN}_")
            match = _match_room_entity(parts, rooms)

            if match is None:
                # No room owns this uid — removed room or removed feature.
                to_remove.append(entity_entry.entity_id)
                continue

            area_id, suffix = match
            if suffix in COVER_ENTITY_SUFFIXES and not rooms[area_id].get("covers"):
                # Cover entity for a room without covers configured — orphaned.
                to_remove.append(entity_entry.entity_id)
            elif suffix in AIR_QUALITY_ENTITY_SUFFIXES and not has_air_quality_sensor(rooms[area_id]):
                to_remove.append(entity_entry.entity_id)

        for eid in to_remove:
            _LOGGER.info("Removing orphaned entity: %s", eid)
            registry.async_remove(eid)
        async_remove_stale_room_devices(self.hass, self.entry.entry_id, set(rooms_with_area(self.hass, rooms)))
