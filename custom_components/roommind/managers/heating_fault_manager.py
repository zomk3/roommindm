"""Rooms that heat but do not get warm: stuck valve, air in the radiator, cold boiler.

A room that heats below its target is compared with the forecast of its model. A fault is a room
that gets colder although the model expects the heating to warm it. The room's own fall is part of
the test because the forecast alone is too strict: the model leaves out the building mass and may
expect a faster change than a healthy room shows.

The model keeps learning during a fault and unlearns the heating within the first hour, before the
room is clearly below its target. The comparison therefore uses a copy of the model from some hours
earlier, which a detected fault keeps, also across restarts. A hint only: nothing here changes the
control.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from ..const import MODE_HEATING, MODE_IDLE
from ..control.mpc_controller import is_mpc_active
from ..control.thermal_model import RCModel, RoomModelManager

MIN_HEATED_MINUTES = 90  # heating time before a verdict; a radiator is warm long before
MIN_HEATED_MINUTES_SLOW = 300  # underfloor heating
MAX_WINDOW_FACTOR = 4  # without a verdict after this many times the minimum: start again
MIN_EXPECTED_RISE_K = 0.5  # the model must expect the heating to warm the room by this
MIN_SHORTFALL_K = 1.0  # and the room must be this much colder than expected
FALL_K = 0.3  # the room got colder by this since the start of the run (sensor steps, noise)
RECOVERED_RISE_K = 0.5  # warmed this much, sun left out: the heating works (again)
BELOW_TARGET_K = 0.5  # a room near its target is warm enough, whatever its valve reports
RISE_WINDOW_S = 1800
RISING_K = 0.2  # warmed this much over RISE_WINDOW_S: the heat is only late
MODEL_COPY_INTERVAL_S = 3600
MODEL_COPIES = 6  # the oldest one is used, about this many hours old
MAX_IDLE_S = 900  # a longer pause ends the observation
MAX_GAP_S = 600  # so does a gap between two cycles (restart, sensor dropout)
FAULT_EXPIRES_S = 48 * 3600  # not confirmed for this long (no heating demand): drop the hint


@dataclass
class _Window:
    """One observation of a heating room."""

    model: RCModel
    source: str
    start_temp: float
    expected: float
    last: float
    low: float = float("inf")
    sun_gain: float = 0.0
    heated_s: float = 0.0
    idle_s: float = 0.0
    recent: deque[tuple[float, float]] = field(default_factory=deque)


@dataclass
class _Fault:
    since: float
    confirmed: float
    source: str
    model: RCModel


class HeatingFaultManager:
    """Compares each heating room with its model and remembers the rooms that stay cold."""

    def __init__(self) -> None:
        self._windows: dict[str, _Window] = {}
        self._faults: dict[str, _Fault] = {}
        # Per room and heat source: (time, model), oldest first
        self._copies: dict[tuple[str, str], deque[tuple[float, RCModel]]] = {}
        self.dirty = False

    def since(self, area_id: str) -> float | None:
        """Unix time the room's fault was detected, None without one."""
        fault = self._faults.get(area_id)
        return fault.since if fault else None

    def interrupt(self, area_id: str) -> None:
        """Drop the running observation: what reached the room is unknown. A known fault stays."""
        self._windows.pop(area_id, None)

    def expire(self, area_id: str, now: float) -> None:
        """Drop a fault that no heating run confirmed for a long time."""
        fault = self._faults.get(area_id)
        if fault and now - fault.confirmed > FAULT_EXPIRES_S:
            self._clear(area_id)

    def observe(
        self,
        area_id: str,
        now: float,
        models: RoomModelManager,
        *,
        mode: str | None,
        power: float,
        temp: float,
        target: float | None,
        outdoor: float,
        source: str,
        slow: bool,
        q_solar: float = 0.0,
        q_residual: float = 0.0,
        q_occupancy: float = 0.0,
    ) -> None:
        """Feed one cycle. ``mode`` and ``power`` are what the devices delivered, as the model learns it."""
        self._copy_model(area_id, now, models, temp, outdoor, source)
        window = self._windows.get(area_id)
        if mode not in (MODE_HEATING, MODE_IDLE) or target is None:
            self.interrupt(area_id)
            return
        if window is not None and (window.source != source or not 0 <= now - window.last <= MAX_GAP_S):
            self.interrupt(area_id)
            window = None
        below_target = temp <= target - BELOW_TARGET_K
        if window is None:
            if mode == MODE_HEATING and (below_target or area_id in self._faults):
                self._start(area_id, now, temp, source)
            return

        heating = mode == MODE_HEATING
        dt = now - window.last
        window.last = now
        window.idle_s = 0.0 if heating else window.idle_s + dt
        if heating:
            window.heated_s += dt
        window.sun_gain += window.model.Q_solar * q_solar * dt / 3600
        window.expected = window.model.predict(
            window.expected,
            outdoor,
            window.model.Q_heat * power if heating else 0.0,
            dt / 60.0,
            q_solar=q_solar,
            q_residual=0.0 if heating else q_residual,
            q_occupancy=q_occupancy,
        )
        window.low = min(window.low, temp)
        window.recent.append((now, temp))
        while now - window.recent[0][0] > RISE_WINDOW_S:
            window.recent.popleft()

        if temp - window.start_temp - window.sun_gain >= RECOVERED_RISE_K:
            self._clear(area_id)
        # A known fault is watched above that line too, so a room that warms up again clears it
        if window.idle_s > MAX_IDLE_S or not (below_target or area_id in self._faults):
            self.interrupt(area_id)
            return
        self._judge(area_id, window, now, temp, below_target, slow)

    def _copy_model(
        self, area_id: str, now: float, models: RoomModelManager, temp: float, outdoor: float, source: str
    ) -> None:
        copies = self._copies.setdefault((area_id, source), deque(maxlen=MODEL_COPIES))
        if copies and 0 <= now - copies[-1][0] < MODEL_COPY_INTERVAL_S:
            return
        if is_mpc_active(models, area_id, True, False, temp, outdoor, heating_source=source):
            copies.append((now, models.get_model(area_id, source)))

    def _start(self, area_id: str, now: float, temp: float, source: str) -> None:
        fault = self._faults.get(area_id)
        if fault is not None:
            if fault.source != source:
                return  # the other heat source says nothing about the broken one
            model = fault.model
        elif copies := self._copies.get((area_id, source)):
            model = copies[0][1]
        else:
            return
        self._windows[area_id] = _Window(model, source, temp, temp, now)

    def _judge(self, area_id: str, window: _Window, now: float, temp: float, below_target: bool, slow: bool) -> None:
        minimum_s = (MIN_HEATED_MINUTES_SLOW if slow else MIN_HEATED_MINUTES) * 60
        if window.heated_s < minimum_s:
            return
        # A cold room stops falling at some point: a known fault only needs a room that does not warm up
        change_limit = 0.0 if area_id in self._faults else -FALL_K
        fault = (
            below_target
            and window.expected - window.start_temp >= MIN_EXPECTED_RISE_K
            and window.expected - temp >= MIN_SHORTFALL_K
            and temp - window.start_temp <= change_limit
            and temp - window.recent[0][1] < RISING_K
            # Cold air came in for a while (airing, exhaust fan) and the heating is making up for it
            and temp - window.low < RECOVERED_RISE_K
        )
        if fault:
            self._confirm(area_id, window, now)
        if fault or window.heated_s >= MAX_WINDOW_FACTOR * minimum_s:
            # Same model copy: the current one may have learned from a fault not yet certain
            self._windows[area_id] = _Window(window.model, window.source, temp, temp, now)

    def _confirm(self, area_id: str, window: _Window, now: float) -> None:
        fault = self._faults.get(area_id)
        if fault is not None:
            fault.confirmed = now
        else:
            self._faults[area_id] = _Fault(now, now, window.source, window.model)
        self.dirty = True

    def _clear(self, area_id: str) -> None:
        if self._faults.pop(area_id, None) is not None:
            self.dirty = True

    def remove_room(self, area_id: str) -> None:
        """Forget the room (deleted, or its model was reset)."""
        self.interrupt(area_id)
        self._clear(area_id)
        for key in [key for key in self._copies if key[0] == area_id]:
            del self._copies[key]

    def prune(self, area_ids: set[str]) -> None:
        """Forget rooms that no longer exist."""
        for area_id in (
            {area_id for area_id, _ in self._copies} | self._windows.keys() | self._faults.keys()
        ) - area_ids:
            self.remove_room(area_id)

    def get_state(self) -> dict[str, dict[str, Any]]:
        """Known faults for the store."""
        return {
            area_id: {
                "since": fault.since,
                "confirmed": fault.confirmed,
                "source": fault.source,
                "model": fault.model.to_dict(),
            }
            for area_id, fault in self._faults.items()
        }

    def load_state(self, data: Any) -> None:
        """Restore the known faults; entries that cannot be read are dropped."""
        self._faults = {}
        for area_id, entry in (data if isinstance(data, dict) else {}).items():
            try:
                self._faults[area_id] = _Fault(
                    float(entry["since"]),
                    float(entry["confirmed"]),
                    str(entry["source"]),
                    # not from_dict: it raises U to 0.1, more than most rooms lose
                    RCModel(**{key: float(value) for key, value in entry["model"].items()}),
                )
            except (KeyError, TypeError, ValueError):
                continue
