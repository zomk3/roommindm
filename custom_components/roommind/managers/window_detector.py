"""Open window without a sensor: the room gets colder faster than it ever does by itself.

Cold air through a window lowers the reading of a room sensor by one to several degrees within
minutes; heat loss through the walls takes hours for that. Two things look alike and are left out:

- A short warm spell that fades (shower, cooking, a dehumidifier that stops). The fall counts from
  the room's usual level of the last hour, not from the peak. With a humidity sensor the water in
  the air must fall too: winter air from outside is dry, a heater that stops takes no water along.
  In 88 days of a real home it fell by 8 to 42 % when a window was opened and by 5 % at most
  otherwise. Without humidity only a larger fall of the temperature counts.
- An air conditioner that stops: the warm air mixes with the colder walls within minutes. The
  caller reports such times as ``disturbed``.

The end cannot be seen for certain, so the pause is short: until the room warms up again, at most
``MAX_PAUSE_S``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from statistics import median

from ..utils.mold_utils import absolute_humidity

DROP_K = 0.8  # with a humidity sensor that confirms it
DROP_WITHOUT_HUMIDITY_K = 1.5
MOISTURE_DROP = 0.07  # share of the water in the air (g/m³) that went
DROP_WINDOW_S = 600
LEVEL_FROM_S = 3600  # the room's usual level: median of the readings between these ages
LEVEL_TO_S = 1200
MIN_OUTDOOR_DIFF_K = 5.0  # warmer outside: an open window does not show in the temperature
RECOVERED_K = 0.3  # warmed this much from the coldest reading: the window is closed again
MAX_PAUSE_S = 1800
MAX_GAP_S = 600  # after a longer gap between two readings the past says nothing


@dataclass
class _Room:
    samples: deque[tuple[float, float, float | None]] = field(default_factory=deque)
    until: float | None = None  # end of the running pause, None without one
    low: float = 0.0


class WindowDetector:
    """Watches the temperature of each room for the fall an open window causes."""

    def __init__(self) -> None:
        self._rooms: dict[str, _Room] = {}

    def until(self, area_id: str) -> float | None:
        """Latest end (Unix time) of the room's pause, None while no open window is assumed."""
        room = self._rooms.get(area_id)
        return room.until if room else None

    def observe(
        self,
        area_id: str,
        now: float,
        temp: float | None,
        outdoor: float | None,
        humidity: float | None = None,
        *,
        disturbed: bool,
    ) -> bool:
        """Feed one cycle; return whether an open window is assumed."""
        room = self._rooms.setdefault(area_id, _Room())
        if room.until is not None:
            if temp is not None:
                room.low = min(room.low, temp)
            if now < room.until and (temp is None or temp < room.low + RECOVERED_K):
                return True
            # Start over: a window still open shows no second fall, so the room is heated again
            self._rooms[area_id] = room = _Room()
        if temp is None or outdoor is None or disturbed:
            room.samples.clear()
            return False
        if room.samples and not 0 <= now - room.samples[-1][0] <= MAX_GAP_S:
            room.samples.clear()
        moisture = absolute_humidity(temp, humidity) if humidity is not None else None
        room.samples.append((now, temp, moisture))
        while now - room.samples[0][0] > LEVEL_FROM_S:
            room.samples.popleft()
        level = [t for ts, t, _ in room.samples if now - ts >= LEVEL_TO_S]
        if not level or temp < outdoor + MIN_OUTDOOR_DIFF_K:
            return False
        recent = [(t, m) for ts, t, m in room.samples if now - ts <= DROP_WINDOW_S]
        drop = min(max(t for t, _ in recent), median(level)) - temp
        if moisture is None:
            if drop < DROP_WITHOUT_HUMIDITY_K:
                return False
        elif drop < DROP_K or moisture > (1 - MOISTURE_DROP) * max(m for _, m in recent if m is not None):
            return False
        room.until = now + MAX_PAUSE_S
        room.low = temp
        return True

    def remove_room(self, area_id: str) -> None:
        """Forget the room."""
        self._rooms.pop(area_id, None)
