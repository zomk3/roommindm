"""Learning: what the devices did, the power they delivered and the thermal model's training."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from ..const import (
    MIN_POWER_FRACTION,
    MODE_COOLING,
    MODE_HEATING,
    MODE_IDLE,
    UPDATE_INTERVAL,
)
from ..control.direct_valve import (
    held_off_opening,
    held_opening,
)
from ..control.mpc_controller import (
    acs_not_heating,
    check_acs_can_heat,
    get_can_heat_cool,
    is_hold_throttled,
)
from ..control.thermal_model import RoomModelManager
from ..managers.ekf_training_manager import EkfTrainingManager
from ..managers.head_offset_tracker import HeadOffsetTracker, shared_offset_key
from ..managers.heat_source_observer import HeatSourceObserver
from ..managers.heat_source_orchestrator import HeatSourcePlan
from ..managers.heating_fault_manager import HeatingFaultManager
from ..managers.residual_heat_tracker import (
    AcReboundTracker,
)
from ..managers.solar_sensor_manager import RoomSolar
from ..utils.device_utils import (
    get_ac_eids,
    get_all_entity_ids,
    get_setback_auto_off,
    get_valve_entities,
)
from ..utils.sensor_utils import runs_by_itself
from ..utils.temp_utils import ha_temp_to_celsius
from .shared import _OWN_MODE, _heating_max

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


# hvac modes in which an AC's reading teaches the learned sensor offset (HeadOffsetTracker)
_HEAD_OFFSET_HVAC_MODES = ("heat", "cool", "heat_cool", "auto")


def _orchestrated_training_power(heat_source_plan: HeatSourcePlan) -> float:
    """Power fraction the EKF trains an orchestrated heating step with.

    Mean over the devices that actually heat. Parked devices (pf 0) used to count
    too, so an AC heating alone next to a parked TRV was booked at half its power
    and the model learned twice its heating rate.
    """
    active = [c.power_fraction for c in heat_source_plan.commands if c.active]
    return sum(active) / len(active) if active else 0.0


class LearningMixin:
    """Learning: what the devices did, the power they delivered and the thermal model's training. Part of RoomMindCoordinator."""

    _ekf_training: EkfTrainingManager
    _heating_faults: HeatingFaultManager
    _outdoor_heating_max: Callable[[], float]
    _idle_since: dict[str, float]
    _heat_stopped_at: dict[str, float]
    _reports_idle: set[str]
    _last_run_pf: dict[str, float]
    _model_inputs: dict[str, dict[str, float]]
    _source_observer: HeatSourceObserver
    current_q_solar: float
    hass: HomeAssistant
    head_offsets: HeadOffsetTracker
    mode_on_since: dict[str, float]
    model_manager: RoomModelManager
    outdoor_temp_effective: float | None
    previous_modes: dict[str, str]
    rebound_tracker: AcReboundTracker

    def _note_model_inputs(
        self,
        area_id: str,
        ekf_mode: str | None,
        ekf_pf: float,
        shading_factor: float | None,
        q_residual: float,
        q_occupancy: float,
        room_solar: RoomSolar | None = None,
    ) -> None:
        """Keep the inputs the EKF learned from this cycle for the history (analytics backtest).

        The history's heating_power is the commanded share; the model learns from the delivered
        one (and from the sun behind the covers), so a backtest needs these to judge the model.
        """
        if ekf_mode not in (MODE_HEATING, MODE_COOLING, MODE_IDLE):
            self._model_inputs.pop(area_id, None)
            return
        sign = 1.0 if ekf_mode == MODE_HEATING else -1.0 if ekf_mode == MODE_COOLING else 0.0
        self._model_inputs[area_id] = {
            "model_power": round(sign * ekf_pf, 3),
            "model_solar": round(
                self.current_q_solar * (shading_factor if shading_factor is not None else 0.0)
                if room_solar is None
                else room_solar.q_effective,
                3,
            ),
            "model_residual": round(q_residual, 3),
            "model_occupancy": q_occupancy,
        }

    async def _observe_and_train(
        self,
        *,
        area_id: str,
        room: dict,
        settings: dict,
        current_temp_raw: float | None,
        mode: str,
        power_fraction: float,
        window_open: bool,
        raw_open: bool,
        external_heat: bool,
        q_residual: float,
        shading_factor: float | None,
        q_occupancy: float,
        has_external_sensor: bool,
        heat_source_plan: Any | None,
        room_solar: RoomSolar | None = None,
        q_rebound: float | None = None,
        heat_target: float | None = None,
        climate_active: bool,
        coil_dry_skip_training: bool = False,
        overheat_hold: bool = False,
        supply_withheld: bool = False,
        ac_drying: bool = False,
        compressor_held: set[str] | None = None,
        setback_eids: Iterable[str] = (),
        delivered_mode: Any = _OWN_MODE,
        shared_power: float | None = None,
    ) -> tuple[str, float]:
        """Observe device state, train EKF, compute display mode.

        ``delivered_mode``: what a room with a shared device really gets (#276), None when unknown;
        ``shared_power``: the power that device was told, not the one this room wished for.

        Returns (display_mode, display_pf).
        """
        # observed_mode/observed_pf: only populated when climate control is off
        observed_mode: str | None = None
        observed_pf = 0.0

        if not climate_active:
            # Climate control disabled (learn-only) — observe device state
            # for training and display.
            observed_mode, observed_pf = self._observe_device_action(room)
            if observed_mode is None and self._devices_lack_hvac_action(room):
                # No hvac_action on any device — fall back to temp-vs-setpoint
                # inference for approximate training (better than skipping).
                # Don't infer for other None reasons (conflicts, unavailable).
                inferred = self._infer_device_mode(room)
                observed_mode = inferred
                observed_pf = 1.0 if inferred != MODE_IDLE else 0.0
            if observed_mode is not None and observed_mode != MODE_IDLE:
                _LOGGER.debug(
                    "Room '%s': device self-regulating (%s), using for training",
                    area_id,
                    observed_mode,
                )

        # For Managed Mode rooms, observe actual device state for display + training.
        # The controller's mode is "intent" (device told to heat), but the device
        # self-regulates and may be idle at setpoint.  See #69.
        managed_display_mode: str | None = None
        managed_display_pf = 0.0
        if climate_active and not has_external_sensor:
            obs_mode, obs_pf = self._observe_device_action(room)
            if obs_mode is not None:
                managed_display_mode = obs_mode
                managed_display_pf = obs_pf
            else:
                managed_display_mode = self._infer_device_mode(room)
                managed_display_pf = 1.0 if managed_display_mode != MODE_IDLE else 0.0

        # Determine mode for EKF training: use observed device state when
        # RoomMind doesn't directly control the device (see #36, #69).
        if climate_active:
            if has_external_sensor:
                # Full Control: controller's commanded mode is truth
                ekf_mode: str | None = mode
                ekf_pf = power_fraction
                # When heat source orchestration is active, adjust ekf_pf to
                # reflect the actual power delivered (not all devices may be
                # heating).
                if heat_source_plan is not None and heat_source_plan.commands:
                    ekf_pf = _orchestrated_training_power(heat_source_plan)
                if delivered_mode is not _OWN_MODE and shared_power is not None:
                    ekf_mode = delivered_mode
                    ekf_pf = 0.0 if delivered_mode in (None, MODE_IDLE) else shared_power
            else:
                # Managed Mode: device self-regulates, use observed/inferred
                # state to avoid training "always heating" (#69).
                ekf_mode = managed_display_mode
                ekf_pf = managed_display_pf
        else:
            ekf_mode = observed_mode  # may be None → skip training
            ekf_pf = observed_pf

        # HA drops calls to unavailable entities and a TRV with an empty battery keeps its
        # valve where it was: with every device unavailable the heat input is unknown (#229)
        if ekf_mode is not None and self._devices_unavailable(room):
            ekf_mode = None
            ekf_pf = 0.0

        # --- Observation-based corrections on the training mode (#150, #241) ---
        # Ghost-heating guard: in Full Control the controller's commanded mode
        # can diverge from what the device actually does.  Near target with
        # setpoint_mode="direct" a device's internal hysteresis can block
        # firing even while RoomMind commands heating/cooling.  Without this
        # guard the EKF receives a heating/cooling label for a period where no
        # energy actually entered the room, which drives alpha toward its
        # upper bound via cross-covariance with a negative innovation.
        # We only override to idle when all active devices unambiguously
        # report idle/off — heating/cooling observations keep the commanded
        # power_fraction so MPC throttling (e.g. pf=0.3) is preserved.
        q_residual_training = q_residual
        # A pinned valve heats whatever its TRV reports; the TRVZB says idle once its own sensor is warm
        valve_held = ekf_mode == MODE_HEATING and any(
            held_opening(eid) for eid in get_valve_entities(room.get("devices", []))
        )
        if climate_active and has_external_sensor and ekf_mode in (MODE_HEATING, MODE_COOLING) and not valve_held:
            obs_mode, _ = self._observe_device_action(room)
            if obs_mode == MODE_IDLE:
                _LOGGER.debug(
                    "Room '%s': ghost-heating guard — commanded %s but devices idle, training as idle",
                    area_id,
                    ekf_mode,
                )
                ekf_mode = MODE_IDLE
                ekf_pf = 0.0
                q_residual_training = 0.0

        # Its group's boiler waits for more rooms or its start delay: no heat comes, the
        # radiator's afterglow stays in q_residual (the tracker saw the stop)
        if supply_withheld and ekf_mode in (MODE_HEATING, MODE_COOLING):
            ekf_mode = MODE_IDLE
            ekf_pf = 0.0

        # Delivered power as the training label (not the commanded one): a TRV's own
        # P band or an AC's control loop runs at (nearly) full output from pf ~0.1 on,
        # so commanded-pf labels inflated beta_h 3-30x in the simulation.
        if climate_active and has_external_sensor and ekf_mode in (MODE_HEATING, MODE_COOLING):
            ekf_pf = self._delivered_training_power(room, ekf_mode, ekf_pf, heat_source_plan)

        # Zero-power normalization: heat source orchestration may yield
        # mean(pf)=0 while the commanded mode is still heating/cooling.
        # Without this the predict step inflates Q_BETA_H through a zero
        # Jacobian (F[0][2]=pf=0) — variance grows without an observable
        # signal and destabilises the alpha↔beta coupling.  Downgrade to idle
        # for a consistent training batch.
        if ekf_mode in (MODE_HEATING, MODE_COOLING) and ekf_pf == 0.0:
            ekf_mode = MODE_IDLE
            q_residual_training = 0.0

        # Compressor min-run hold (#436): the room is IDLE but a held unit keeps running.
        # Training that as idle drifts alpha and empties the rebound charge mid-run, so
        # the step is skipped and the charge follows the unit actually running.
        hold_running: str | None = None
        if climate_active and has_external_sensor and compressor_held and ekf_mode == MODE_IDLE:
            obs_mode, _ = self._observe_device_action(room, compressor_held)
            if obs_mode in (MODE_HEATING, MODE_COOLING):
                hold_running = obs_mode

        # Update thermal model with observation (EKF online learning).
        # The filter must NOT train with a degenerate outdoor fallback (e.g.
        # using room temp when the sensor is unavailable): F[0][1] collapses
        # toward 0, alpha drifts under process noise and eventually pegs at
        # the upper bound (see #301).  Skip the update — and flush any
        # accumulated batch — when no real outdoor source is available.
        # Same flush for a coil dry run in "dry" mode: the compressor is really
        # cooling, so training that window as idle would drift alpha (spec 9.3).
        learning_active = room.get("learning_enabled", True)
        source_observation = room.get("_thermal_inputs")
        if source_observation is None:
            source_observation = self._source_observer.observe(self.hass, room, settings, ekf_mode)
        observed_thermal_mode = room.get("_observed_thermal_mode", self._source_observer.observed_modes.get(area_id))
        heating_source, dehumidifier_kw = source_observation
        if heating_source is not None and observed_thermal_mode is not None:
            ekf_mode = observed_thermal_mode
            ekf_pf = 0.0 if ekf_mode == MODE_IDLE else 1.0
        if heating_source is None or dehumidifier_kw is None:
            self._ekf_training.clear(area_id, resync=True)
            if current_temp_raw is not None:
                self.model_manager.sync_temperature(area_id, current_temp_raw)
            ekf_mode = None
        now = time.time()
        self._heating_faults.expire(area_id, now)
        if (
            climate_active
            and has_external_sensor
            and heating_source is not None
            and dehumidifier_kw is not None
            and not coil_dry_skip_training
            and not ac_drying
            and hold_running is None
            and not window_open
            and not raw_open
            # Valves held open after an overheat-protected boiler stop: the boiler water's heat is
            # an input the model does not know, so those few minutes are left out (resync after)
            and not overheat_hold
            and current_temp_raw is not None
            and self.outdoor_temp_effective is not None
        ):
            self._heating_faults.observe(
                area_id,
                now,
                self.model_manager,
                mode=ekf_mode,
                power=ekf_pf,
                temp=current_temp_raw,
                target=heat_target,
                outdoor=self.outdoor_temp_effective,
                source=heating_source,
                slow=room.get("heating_system_type") == "underfloor",
                q_solar=self.current_q_solar * (shading_factor if shading_factor is not None else 0.0)
                if room_solar is None
                else room_solar.q_effective,
                q_residual=q_residual_training,
                q_occupancy=q_occupancy,
            )
        else:
            self._heating_faults.interrupt(area_id)
        if (
            learning_active
            and heating_source is not None
            and dehumidifier_kw is not None
            and not coil_dry_skip_training
            and not ac_drying
            and hold_running is None
            and current_temp_raw is not None
            and self.outdoor_temp_effective is not None
        ):
            can_heat, can_cool = get_can_heat_cool(
                room, acs_can_heat=check_acs_can_heat(self.hass, room, outdoor_heating_max=_heating_max(settings))
            )
            self._ekf_training.process(
                area_id=area_id,
                current_temp=current_temp_raw,
                T_outdoor=self.outdoor_temp_effective,
                ekf_mode=ekf_mode,
                ekf_pf=ekf_pf,
                window_open=window_open,
                raw_open=raw_open,
                external_heat=external_heat,
                q_residual=q_residual_training,
                # A sun sensor's input already sits behind the covers where it should
                shading_factor=(shading_factor if shading_factor is not None else 0.0) if room_solar is None else 1.0,
                q_solar=self.current_q_solar if room_solar is None else room_solar.q_effective,
                can_heat=can_heat,
                can_cool=can_cool,
                dt_minutes=UPDATE_INTERVAL / 60.0,
                q_occupancy=q_occupancy,
                q_rebound=q_rebound,
                heating_source=heating_source,
                dehumidifier_kw=dehumidifier_kw,
            )
            self._note_model_inputs(
                area_id, ekf_mode, ekf_pf, shading_factor, q_residual_training, q_occupancy, room_solar
            )
        else:
            self._model_inputs.pop(area_id, None)
            # A held unit or a coil dry run keeps the old resume (learn the change across the
            # pause): in the sim it offsets the air relaxing after a heating run, a resync
            # gave beta_s 3.2 -> 5.0 in compressor-hold-mixed-room.
            # Dry for humidity (#440) runs for hours: learning its whole change as one step dragged
            # alpha up 5x (sim ac-dry-humid-summer), so the model resyncs after it. Idle steps of
            # the first 30 min after it are left out too: the air warming back to the walls went
            # into beta_s (3.1 vs 1.2) and, as rebound charge, into beta_c (ratio 4.7, sim ac-dry-cooling-day)
            device_pause = hold_running is not None or coil_dry_skip_training
            observed = learning_active and current_temp_raw is not None and self.outdoor_temp_effective is not None
            self._ekf_training.clear(area_id, resync=not (device_pause and observed))
        # Same mode the EKF learns from, so the charge matches its labels.
        self.rebound_tracker.update(area_id, hold_running or ekf_mode)

        # Update mode-start tracking for min-run enforcement in the next cycle
        _prev_mode = self.previous_modes.get(area_id, MODE_IDLE)
        if mode != MODE_IDLE and _prev_mode != mode:
            self.mode_on_since[area_id] = time.time()
        elif mode == MODE_IDLE:
            self.mode_on_since.pop(area_id, None)
        if _prev_mode == MODE_HEATING and mode != MODE_HEATING:
            self._heat_stopped_at[area_id] = time.time()
        if mode == MODE_IDLE and any(
            get_setback_auto_off(room["devices"], eid) and runs_by_itself(self.hass, eid, self._reports_idle)
            for eid in {*setback_eids, *(compressor_held or ())}
        ):
            # The unit still runs by itself or for its group: no pause yet that setback_auto_off could end (#692)
            self._idle_since[area_id] = time.time()
        elif mode == MODE_IDLE:
            self._idle_since.setdefault(area_id, time.time())
        else:
            self._idle_since.pop(area_id, None)
            self._last_run_pf[area_id] = power_fraction
        self.previous_modes[area_id] = mode

        # Compute display mode: show actual device state when RoomMind doesn't
        # directly control the device, without affecting internal tracking
        # (residual heat, valve actuation, _previous_modes).  See #36, #69.
        if climate_active:
            if has_external_sensor:
                # Full Control: controller's mode is authoritative
                display_mode = mode
                display_pf = power_fraction
                if compressor_held and mode == MODE_IDLE:
                    # The room is satisfied, but the held unit keeps running until its min run ends (#452)
                    held_mode, held_pf = self._observe_device_action(room, compressor_held)
                    if held_mode is None:
                        held_mode = self._infer_device_mode(room, compressor_held)
                        held_pf = 1.0 if held_mode != MODE_IDLE else 0.0
                    if held_mode != MODE_IDLE:
                        # A held valve sits at the minimum opening, not at the last run's power
                        if any(is_hold_throttled(eid) for eid in compressor_held) or all(
                            held_opening(eid) is not None for eid in compressor_held
                        ):
                            held_pf = MIN_POWER_FRACTION
                        else:
                            held_pf = self._last_run_pf.get(area_id, held_pf)
                    display_mode, display_pf = held_mode, held_pf
            else:
                # Managed Mode: show observed/inferred device state (#69)
                display_mode = managed_display_mode if managed_display_mode is not None else mode
                display_pf = managed_display_pf if managed_display_mode is not None else power_fraction
        else:
            if observed_mode is not None and observed_mode != MODE_IDLE:
                display_mode = observed_mode
                display_pf = observed_pf
            elif observed_mode is None:
                display_mode = self._infer_device_mode(room)
                display_pf = 1.0 if display_mode != MODE_IDLE else 0.0
            else:
                display_mode = MODE_IDLE
                display_pf = 0.0

        return display_mode, display_pf

    def _observe_head_offsets(
        self, room: dict, room_temp: float | None, shared_eids: frozenset[str] = frozenset()
    ) -> None:
        """Feed each AC's own reading against a fresh room reading into the offset tracker."""
        now = time.time()
        for device_eid in get_ac_eids(room.get("devices", [])):
            state = self.hass.states.get(device_eid)
            eid = shared_offset_key(device_eid, room["area_id"]) if device_eid in shared_eids else device_eid
            if state is None or state.state in ("unavailable", "unknown"):
                self.head_offsets.observe(eid, None, None, None, now)
                continue
            raw = state.attributes.get("current_temperature")
            try:
                device_temp = ha_temp_to_celsius(self.hass, float(raw)) if raw is not None else None
            except (TypeError, ValueError):
                device_temp = None
            # Only a unit that is on: the idle offset is used for the setback, where the unit stays
            # on, and some integrations stop updating current_temperature while the unit is off
            action = state.attributes.get("hvac_action") if state.state in _HEAD_OFFSET_HVAC_MODES else None
            self.head_offsets.observe(eid, action, device_temp, room_temp, now)

    def _read_device_temp(self, room: dict) -> float | None:
        """Read current_temperature from the first thermostat or AC entity."""
        for entity_id in get_all_entity_ids(room.get("devices", [])):
            state = self.hass.states.get(entity_id)
            if state and state.attributes.get("current_temperature") is not None:
                try:
                    return float(state.attributes["current_temperature"])
                except (ValueError, TypeError):
                    continue
        return None

    def _observe_device_action(self, room: dict, entity_ids: Iterable[str] | None = None) -> tuple[str | None, float]:
        """Observe actual hvac_action from climate devices for model training.

        When climate control is disabled, devices may still self-regulate.
        This method reads the actual device state so the EKF receives
        correct mode information instead of blindly assuming idle.

        Returns (observed_mode, power_fraction):
          - ("heating", 1.0) / ("cooling", 1.0) / ("idle", 0.0) when conclusive
          - (None, 0.0) when state is unobservable (caller should skip training)

        ``entity_ids`` limits the observation to these devices (default: all of the room).
        """
        dominated: str | None = None

        for eid in entity_ids if entity_ids is not None else get_all_entity_ids(room.get("devices", [])):
            state = self.hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown"):
                continue

            # Device explicitly off → conclusively idle
            if state.state == "off":
                if dominated is None:
                    dominated = "idle"
                continue

            # Device in an active hvac_mode → need hvac_action to determine firing
            action = state.attributes.get("hvac_action")
            if action is None:
                # No hvac_action attribute → can't tell if firing → unobservable
                return (None, 0.0)

            if action in ("heating", "preheating"):
                if dominated == "cooling":
                    return (None, 0.0)  # conflicting → skip
                dominated = "heating"
            elif action == "cooling":
                if dominated == "heating":
                    return (None, 0.0)  # conflicting → skip
                dominated = "cooling"
            elif action in ("idle", "off"):
                if dominated is None:
                    dominated = "idle"
            else:
                # drying, fan, etc. — unknown thermal effect → skip
                return (None, 0.0)

        if dominated is None:
            return (None, 0.0)  # no devices or all unavailable

        pf = 1.0 if dominated in ("heating", "cooling") else 0.0
        return (dominated, pf)

    def _delivered_training_power(
        self, room: dict, mode: str, commanded_pf: float, heat_source_plan: Any | None
    ) -> float:
        """Share of the driven devices that report running in ``mode`` (EKF training label).

        Driven devices: the plan's active commands with orchestration, else every device
        that is not off (without the ACs of a heat only room with thermostats). A parked
        device still running (compressor hold) delivers, so it counts as well. A heat pump that is defrosting delivers no heat (0.0).
        TRVs with direct valve control count with the opening they are held at, devices
        without a usable ``hvac_action`` with their commanded pf; no observable device at
        all keeps ``commanded_pf``.
        """
        running_actions = ("heating", "preheating") if mode == MODE_HEATING else ("cooling",)
        if heat_source_plan is not None and heat_source_plan.commands:
            driven = {c.entity_id: c.power_fraction for c in heat_source_plan.commands if c.active}
            parked = [c.entity_id for c in heat_source_plan.commands if not c.active]
        else:
            driven = dict.fromkeys(get_all_entity_ids(room.get("devices", [])), commanded_pf)
            parked = []
            if mode == MODE_HEATING:
                # ACs that sit heating out (#476); a fan_only unit would read as delivering nothing
                parked = sorted(acs_not_heating(room, outdoor_heating_max=self._outdoor_heating_max()))
                for eid in parked:
                    driven.pop(eid, None)
        valve_eids = get_valve_entities(room.get("devices", []))
        labels: list[float] = []
        for eid, pf in driven.items():
            state = self.hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown"):
                continue
            held = held_opening(eid) if eid in valve_eids and mode == MODE_HEATING else None
            if state.state == "off" and (held is None or held_off_opening(eid) is None):
                continue
            action = state.attributes.get("hvac_action")
            if eid in valve_eids and mode == MODE_HEATING:
                # The valve sits at the opening RoomMind holds; its hvac_action says only that it is
                # open, and a TRV that is kept off while its valve is held (#537) says nothing at all
                labels.append(held if held is not None else pf)
            elif action in running_actions:
                labels.append(1.0)
            elif action in ("idle", "off", "heating", "preheating", "cooling", "defrosting"):
                labels.append(0.0)
            else:
                labels.append(pf)
        for eid in parked:
            state = self.hass.states.get(eid)
            if state is not None and state.attributes.get("hvac_action") in running_actions:
                labels.append(1.0)
        return sum(labels) / len(labels) if labels else commanded_pf

    def _devices_unavailable(self, room: dict) -> bool:
        """Return True when the room has devices and every one of them reports unavailable."""
        eids = get_all_entity_ids(room.get("devices", []))
        return bool(eids) and all(
            (state := self.hass.states.get(eid)) is not None and state.state == "unavailable" for eid in eids
        )

    def _devices_lack_hvac_action(self, room: dict) -> bool:
        """Return True if at least one active device lacks hvac_action.

        Used to distinguish 'missing attribute' from other reasons
        _observe_device_action returns None (conflicts, unavailable, etc.).
        """
        for eid in get_all_entity_ids(room.get("devices", [])):
            state = self.hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown", "off"):
                continue
            if state.attributes.get("hvac_action") is None:
                return True
        return False

    def _infer_device_mode(self, room: dict, entity_ids: Iterable[str] | None = None) -> str:
        """Infer heating/cooling from hvac_mode when hvac_action is unavailable.

        Compares current_temperature to the device setpoint to avoid showing
        'Heating' when the thermostat is in heat mode but already at target.
        Used for display and as a fallback for EKF training when hvac_action
        is missing (Managed Mode and learn-only mode).  See #69, #332.

        Handles single-setpoint modes ('heat', 'cool') and range modes
        ('heat_cool', 'auto') — the latter via ``target_temp_low`` /
        ``target_temp_high``.  A range mode without explicit low/high
        setpoints is ambiguous, so it stays idle (conservative, see #332).
        """
        for eid in entity_ids if entity_ids is not None else get_all_entity_ids(room.get("devices", [])):
            state = self.hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown", "off"):
                continue
            current = state.attributes.get("current_temperature")
            setpoint = state.attributes.get("temperature")
            if state.state == "heat":
                if current is not None and setpoint is not None and current >= setpoint:
                    continue  # at or above setpoint — not actively heating
                return MODE_HEATING
            if state.state == "cool":
                if current is not None and setpoint is not None and current <= setpoint:
                    continue  # at or below setpoint — not actively cooling
                return MODE_COOLING
            if state.state in ("heat_cool", "auto"):
                # Range mode: the device fires only once the room temp leaves
                # the [low, high] dead-band.  Above high → cooling, below low →
                # heating, within the band (or setpoints missing) → idle.
                low = state.attributes.get("target_temp_low")
                high = state.attributes.get("target_temp_high")
                if current is not None and high is not None and current > high:
                    return MODE_COOLING
                if current is not None and low is not None and current < low:
                    return MODE_HEATING
                continue
        return MODE_IDLE

    def _note_confidence_days(self, room_states: dict[str, dict]) -> None:
        """Daily confidence snapshot per learned room for the analytics model chart."""
        day = dt_util.now().date().isoformat()
        known = set(self.model_manager.get_room_ids())
        for area_id, rs in room_states.items():
            if area_id in known:
                self.model_manager.get_estimator(area_id).note_confidence_day(day, bool(rs.get("mpc_active")))
