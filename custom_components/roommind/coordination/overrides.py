"""Overrides the coordinator ends or seeds: presence leaving, unchanged held values, pending seeds."""

from __future__ import annotations

import logging
import time

from homeassistant.core import HomeAssistant

from ..const import (
    OVERRIDE_TURN_ON_REFRESH_DELAY_S,
    PRESENCE_OVERRIDE_END,
    PRESENCE_OVERRIDE_END_DELAY_S,
    is_heat_source_override_active,
    is_override_active,
    presence_override_mode,
)
from ..store import get_store
from ..utils.presence_utils import PRESENCE_AWAY, PRESENCE_HOME, presence_state

_LOGGER = logging.getLogger("custom_components.roommind.coordinator")


_OVERRIDE_CLEARED = {"override_heat": None, "override_cool": None, "override_until": None, "override_type": None}


class OverrideSeedMixin:
    """Overrides the coordinator ends or seeds: presence leaving, unchanged held values, pending seeds. Part of RoomMindCoordinator."""

    _override_away_since: dict[str, float]
    _override_seeded_at: dict[str, float]
    hass: HomeAssistant

    def note_override_seed(self, area_id: str) -> None:
        """Mark an override just seeded by switching the override entity on.

        Until the caller's real targets arrive (or the grace period ends) the seed
        is not evaluated: an override lifts the outdoor gate, so acting on a
        placeholder band can start the AC against it (#447). In memory only.
        """
        self._override_seeded_at[area_id] = time.monotonic()

    def clear_override_seed(self, area_id: str) -> None:
        """Forget the seed marker: the override now holds values the user chose."""
        self._override_seeded_at.pop(area_id, None)

    def is_override_seed_pending(self, area_id: str) -> bool:
        """Return True while a fresh seed is still masked (read-only, unlike the masking itself)."""
        seeded_at = self._override_seeded_at.get(area_id)
        return seeded_at is not None and time.monotonic() - seeded_at < OVERRIDE_TURN_ON_REFRESH_DELAY_S

    def _without_pending_override_seed(self, room: dict) -> dict:
        """Return *room* as if no override existed while a fresh seed is pending."""
        area_id = room.get("area_id", "unknown")
        seeded_at = self._override_seeded_at.get(area_id)
        if seeded_at is None:
            return room
        if time.monotonic() - seeded_at >= OVERRIDE_TURN_ON_REFRESH_DELAY_S:
            del self._override_seeded_at[area_id]
            return room
        return {**room, "override_heat": None, "override_cool": None, "override_until": None, "override_type": None}

    def _end_override_when_everyone_left(self, room: dict, settings: dict) -> dict:
        """End the override once the house has been empty for a while (presence_override "end").

        Only leaving ends it: the override is armed once someone was home while it
        ran (``override_home_seen``, persisted, so leaving while HA was off counts),
        so one set from away survives the empty house and the arrival. Unknown
        presence counts as home and restarts the wait. Returns the room without the
        override for this cycle, the store is cleared in the background.
        """
        area_id = room.get("area_id", "unknown")
        if not is_override_active(room) or room.get("ignore_presence", False):
            self._override_away_since.pop(area_id, None)
            return room
        state = presence_state(self.hass, room, settings)
        if state != PRESENCE_AWAY:
            self._override_away_since.pop(area_id, None)
            if state == PRESENCE_HOME and not room.get("override_home_seen", False):
                self.hass.async_create_task(
                    get_store(self.hass).async_update_room(area_id, {"override_home_seen": True})
                )
                return {**room, "override_home_seen": True}
            return room
        if presence_override_mode(settings) != PRESENCE_OVERRIDE_END or not room.get("override_home_seen", False):
            self._override_away_since.pop(area_id, None)
            return room
        now = time.time()
        away_since = self._override_away_since.setdefault(area_id, now)
        if now - away_since < PRESENCE_OVERRIDE_END_DELAY_S:
            return room
        del self._override_away_since[area_id]
        _LOGGER.info("Room '%s': everyone left, the temporary temperature ends", area_id)
        self.hass.async_create_task(self._async_end_override_if_unchanged(area_id, room))
        return {**room, **_OVERRIDE_CLEARED, "override_home_seen": False}

    async def _async_end_override_if_unchanged(self, area_id: str, held: dict) -> None:
        """Clear the override that ended, unless one was set or changed since the cycle read the room."""
        store = get_store(self.hass)
        current = store.get_room(area_id)
        if current is None or any(current.get(k) != held.get(k) for k in _OVERRIDE_CLEARED):
            return
        await store.async_update_room(area_id, dict(_OVERRIDE_CLEARED))

    def _expire_heat_source_override(self, room: dict) -> dict:
        """Return the room without an expired source override and clear it race-safely."""
        source = room.get("heat_source_override")
        if source is None or is_heat_source_override_active(room):
            return room
        until = room.get("heat_source_override_until")
        area_id = room.get("area_id", "unknown")
        self.hass.async_create_task(self._async_end_heat_source_override_if_unchanged(area_id, source, until))
        return {**room, "heat_source_override": None, "heat_source_override_until": None}

    async def _async_end_heat_source_override_if_unchanged(
        self, area_id: str, source: str, until: float | None
    ) -> None:
        """Do not erase a source override replaced while the room cycle was running."""
        store = get_store(self.hass)
        current = store.get_room(area_id)
        if (
            current is None
            or current.get("heat_source_override") != source
            or current.get("heat_source_override_until") != until
        ):
            return
        await store.async_update_room(
            area_id,
            {"heat_source_override": None, "heat_source_override_until": None},
        )
